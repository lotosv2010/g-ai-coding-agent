"""交互式 REPL：多轮对话、流式输出与斜杠命令。

会话历史完全由 LangGraph checkpointer 承担（`thread_id` 为会话键），
本模块只负责：续接/切换会话、流式渲染、失败后分叉回退。
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING, Any, cast

from langchain_core.messages import AIMessageChunk, HumanMessage

from g_ai_coding_agent.agents import (
    DETAIL_KEYS,
    AgentBuildError,
    AgentBundle,
    SessionMeta,
    SessionStore,
    build_agent,
    decline_elicitations,
    memory_status,
    new_thread_id,
    open_checkpointer,
    pending_approvals,
    pending_elicitations,
    skill_catalog,
)
from g_ai_coding_agent.config import RuntimePaths, Settings, get_settings
from g_ai_coding_agent.config.defaults import DEFAULT_APPROVAL
from g_ai_coding_agent.llm import ProviderConfigError, available_models
from g_ai_coding_agent.mcps import McpToolHandle, load_mcp_tools
from g_ai_coding_agent.mcps.rag import SERVER_NAME as RAG_SERVER_NAME
from g_ai_coding_agent.rag import RagConfigError, RagError, build_rag_client

from .approval import review
from .commands import COMMANDS, HELP_TEXT, CommandSpec, parse_command
from .prompt import read_line
from .render import (
    ICON_REPLY,
    MarkdownStream,
    ReasoningStream,
    Spinner,
    chunk_reasoning,
    chunk_text,
    console,
    format_local_time,
    print_agents,
    print_banner,
    print_error,
    print_event,
    print_exec_output,
    print_exec_status,
    print_incomplete_turn,
    print_info,
    print_markdown,
    print_mcp_status,
    print_memory_status,
    print_models,
    print_rag_result,
    print_rag_status,
    print_session_banner,
    print_session_persist_hint,
    print_skills,
    print_tool_error,
    print_tool_start,
)
from .select import Choice, select
from .trace import TraceRenderer, print_user_input

if TYPE_CHECKING:
    from langchain_core.runnables import RunnableConfig
    from langgraph.checkpoint.base import BaseCheckpointSaver

#: `pending_redo` 的特殊值：本轮之前没有任何检查点（首轮就失败），回退方式是删掉整个 thread。
_REDO_EMPTY = "empty"


async def run_repl(
    model_name: str | None = None,
    *,
    paths: RuntimePaths,
    trace: bool = False,
    spinner: Spinner | None = None,
) -> None:
    """进入交互循环；`model_name` 可为别名、`provider:model` 或 None。

    `paths` 由 CLI 一次解析后传入（工作区、状态目录、会话库、两层记忆），
    `/model` 重建智能体时沿用同一份，不会重新按 cwd 推导。
    `trace` 为真时逐步打印模型推理、工具调用与结果（见 `cli/trace.py`）。
    `spinner` 由 CLI 在导入本模块前启动，装配完成后由这里停掉。
    """
    settings = get_settings()
    db_path = paths.session_db
    spinner = spinner or Spinner()
    mcp = McpToolHandle()

    try:
        # 全 REPL 只开一个 saver：/model 重建 agent 时复用同一连接。
        async with open_checkpointer(db_path) as ckpt, SessionStore.open(db_path) as store:
            spinner.start("Loading agent…")
            error: str | None = None
            hint_init = False
            try:
                # 首次启用要拉起 MCP 进程（如 npx 下载浏览器），放在 spinner 期间；失败只降级成「无工具」。
                mcp = await load_mcp_tools(
                    settings, state_dir=paths.state_dir, project_root=paths.project_root
                )
                bundle = build_agent(
                    model_name,
                    checkpointer=ckpt.saver,
                    settings=settings,
                    paths=paths,
                    mcp_tools=mcp.tools,
                )
            except ProviderConfigError as exc:
                error, hint_init = str(exc), True
            except AgentBuildError as exc:
                error = str(exc)
            finally:
                spinner.stop()

            if mcp.error:
                print_info(f"MCP 服务不可用：{mcp.error}")
            elif mcp.failed:
                print_info(f"MCP 服务连接失败，已跳过：{mcp.failure_note}")
            if error is not None:
                print_error(error)
                if hint_init:
                    print_info("运行 `gaca init` 重新配置后重试。")
                return

            if not ckpt.persistent:
                print_session_persist_hint(ckpt.detail)

            session = _Session(
                bundle=bundle,
                store=store,
                saver=ckpt.saver,
                settings=settings,
                paths=paths,
                spinner=spinner,
                trace=trace,
                mcp=mcp,
            )
            await session.start(model_name)
            await session.loop()
    finally:
        # Windows 上不关 MCP 客户端会残留 node / chromium 孤儿进程；`return` 也走这里。
        await mcp.aclose()


class _Printer:
    """流式渲染模型输出：思考内容灰色即时写，正式回答按 Markdown 渲染。

    思考增量直接逐字输出（见 `ReasoningStream`）；正文按行渲染，普通段落凑齐
    换行就出，代码围栏与列表、表格成组，兼顾首字延迟与 Markdown 样式。
    """

    def __init__(self, spinner: Spinner | None = None) -> None:
        self._run_id: str | None = None
        self._answered = False
        self._stream = MarkdownStream(emit=self._emit)
        self._thinking = ReasoningStream(on_activity=self._stop_spinner)
        self._spinner = spinner

    def feed(self, chunk: Any, meta: dict[str, Any]) -> None:
        if not _is_main_model_chunk(chunk, meta):
            return
        text = chunk_text(chunk)
        reasoning = chunk_reasoning(chunk)
        if not text and not reasoning:
            return
        # 同一轮里「说一句 → 调工具 → 再说」是不同 id，段间先收尾。
        if self._run_id is not None and chunk.id != self._run_id:
            self.flush()
        self._run_id = chunk.id
        if reasoning:
            self._thinking.feed(reasoning)
        if text:
            # 正文开始即结束思考段，两类文本不交错。
            self._thinking.finish()
            self._stream.feed(text)

    def flush(self) -> None:
        """把缓冲的剩余文本打出来（段结束、工具行之前、本轮结束）。"""
        self._thinking.finish()
        self._stream.flush()

    def _stop_spinner(self) -> None:
        # 第一段输出要出现时先停掉等待指示，避免和输出抢同一行。
        if self._spinner is not None:
            self._spinner.stop()

    def _emit(self, text: str) -> None:
        self._stop_spinner()
        if not self._answered:
            self._answered = True
            print_event(ICON_REPLY, "生成回答", icon_style="bold cyan", label_style="bold")
        print_markdown(text)


class _Session:
    """一次 REPL 生命周期内的可变状态。"""

    def __init__(
        self,
        *,
        bundle: AgentBundle,
        store: SessionStore,
        saver: BaseCheckpointSaver,
        settings: Settings,
        paths: RuntimePaths,
        spinner: Spinner,
        trace: bool = False,
        mcp: McpToolHandle | None = None,
    ) -> None:
        self.bundle = bundle
        self.store = store
        self.saver = saver
        self.settings = settings
        self.paths = paths
        self.spinner = spinner
        self.trace = trace
        # MCP 句柄在 REPL 生命周期内复用：`/model` 重建只换模型，不重连 MCP 服务。
        self.mcp = mcp or McpToolHandle()
        self.thread_id = ""
        self.model_name: str | None = None
        # 上一轮失败时的回退锚点：checkpoint_id 或 "empty"；None 表示无需回退。
        self.pending_redo: str | None = None

    # ---------- 启动与切换 ----------

    def _print_banner(self) -> None:
        print_banner(
            self.bundle.label,
            workspace=self.paths.workspace_root,
            exec_status=self.bundle.exec_status.status if self.bundle.exec_status else None,
        )

    async def start(self, model_name: str | None) -> None:
        """启动一律开新会话；要接回历史会话用 `/resume` 显式选择。"""
        self.model_name = model_name
        await self.new_session()

    async def new_session(self) -> None:
        self.thread_id = new_thread_id()
        self.pending_redo = None
        await self.store.touch(self.thread_id, model=self.bundle.label)
        self._print_banner()

    async def resume_session(self) -> None:
        """`/resume`：列出历史会话，方向键选择后切换。"""
        metas = await self.store.list()
        if not metas:
            print_info("还没有历史会话。")
            return
        choices = [
            Choice(
                label=meta.preview or "（空会话）",
                description=(
                    f"{format_local_time(meta.updated_at)} · {meta.model or '未知模型'}"
                    f" · {meta.thread_id[:8]}"
                ),
            )
            for meta in metas
        ]
        default = next((i for i, meta in enumerate(metas) if meta.thread_id == self.thread_id), 0)
        index = select("恢复会话", choices, default=default)
        if index is None:
            return
        await self._activate(metas[index].thread_id, meta=metas[index])

    async def _activate(self, thread_id: str, *, meta: SessionMeta | None = None) -> None:
        self.thread_id = thread_id
        self.pending_redo = None
        state = await self.bundle.agent.aget_state(self._thread_config())
        if state.next:
            print_incomplete_turn()
            await self._resume_pending()
            state = await self.bundle.agent.aget_state(self._thread_config())

        if meta is None:
            meta = await self.store.get(thread_id)
        count = len(state.values.get("messages", []))
        self._print_banner()
        if meta is not None:
            print_session_banner(
                meta.preview,
                updated_at=meta.updated_at,
                model=meta.model or self.bundle.label,
                count=count,
            )

    async def switch_model(self, name: str | None) -> None:
        """`/model`：不带参数时方向键选择，带参数时按名称直接切换。"""
        if not name:
            await self._pick_model()
            return
        await self._apply_model(name)

    async def _pick_model(self) -> None:
        models = available_models()
        if not models:
            print_models(models, self.bundle.label)
            return
        aliases = sorted(models)
        current = self._current_alias(models)
        choices = [
            Choice(
                alias,
                models[alias] + ("  （当前）" if alias == current else ""),
            )
            for alias in aliases
        ]
        default = aliases.index(current) if current in aliases else 0
        index = select("选择模型", choices, default=default)
        if index is None or aliases[index] == current:
            return
        await self._apply_model(aliases[index])

    def _current_alias(self, models: dict[str, str]) -> str | None:
        """当前模型对应的别名：`/model` 时把光标停在它上面。"""
        if self.model_name in models:
            return self.model_name
        for alias, target in models.items():
            if target == self.bundle.label or self.bundle.label.endswith(f":{target}"):
                return alias
        return None

    async def _apply_model(self, name: str) -> None:
        try:
            bundle = build_agent(
                name,
                checkpointer=self.saver,
                settings=self.settings,
                paths=self.paths,
                # 沿用已解析的执行器：重建只换模型，不重复探测 docker。
                exec_status=self.bundle.exec_status,
                # 复用已预取的 MCP 工具，不重连服务。
                mcp_tools=self.mcp.tools,
            )
        except (ProviderConfigError, AgentBuildError) as exc:
            print_error(str(exc))
            return
        self.bundle = bundle
        self.model_name = name
        await self.store.touch(self.thread_id, model=bundle.label)
        print_info(f"已切换模型：{bundle.label}（当前会话历史保留）")

    def _show_memory(self) -> None:
        """`/memory`：启动时快照下的两层记忆文件占用与预算。"""
        rows = memory_status(self.paths) if self.settings.memory_enabled else []
        print_memory_status(
            rows,
            project_memory=self.paths.project_memory,
            global_memory=self.paths.global_memory,
            enabled=self.settings.memory_enabled,
        )

    def _show_exec(self) -> None:
        """`/exec`：执行器、工作目录与审批模式。"""
        print_exec_status(
            self.bundle.exec_status.status if self.bundle.exec_status else None,
            approval=self.settings.execute_approval or DEFAULT_APPROVAL,
        )

    def _show_mcp(self) -> None:
        """`/mcp`：MCP 开关、各服务与其工具、连接状态。"""
        # 内置 rag 服务独立于总开关：只开知识库时也要能看到它是启用状态。
        enabled = self.settings.mcp_enabled or self.settings.rag_enabled
        if enabled:
            # 总开关关着时第三方服务不会启动，不能列出来显示成「无工具」。
            servers = dict(self.settings.mcp_servers or {}) if self.settings.mcp_enabled else {}
            if self.settings.rag_enabled:
                servers.setdefault(RAG_SERVER_NAME, {})
            for name in self.mcp.servers:
                servers.setdefault(name, {})
        else:
            # 全关时仍列出已配置项，让用户知道启用后有哪些服务。
            servers = dict(self.settings.mcp_servers or {})
        print_mcp_status(self.mcp, servers=servers, enabled=enabled)

    async def _show_skills(self, argument: str | None) -> None:
        """`/skills`：三个来源的技能清单；`/skills reload` 清掉 thread 缓存再重读。

        清单直接调 `skill_catalog()` 读后端，不读图状态：`skills_metadata` 只在
        `before_agent` 里写，新会话第一次发言之前是空的，读状态会显示「未加载到」。
        重载只清缓存——下一轮 `before_agent` 会重新扫描，届时新增/修改的技能才生效。
        """
        if argument is not None and argument != "reload":
            print_error("用法：/skills 或 /skills reload")
            return

        if self.bundle.backend is None:
            print_error("当前后端不支持技能（未装配文件系统后端）。")
            return

        if argument == "reload":
            try:
                # 清掉缓存标记本身，内容由下一轮 before_agent 重写；刷新后立即使新清单可见。
                await self.bundle.agent.aupdate_state(
                    self._thread_config(), {"skills_metadata": None}
                )
            except Exception as exc:  # noqa: BLE001 - 新会话可能还没有检查点
                print_error(f"重载失败：{exc}")
                return
            print_info("已清空技能缓存，下一轮重新读取。")

        entries, errors = skill_catalog(self.bundle.backend)
        print_skills(
            entries,
            errors=errors,
            user_skills=self.paths.user_skills,
            project_skills=self.paths.project_skills,
        )

    async def _show_agents(self, argument: str | None) -> None:
        """`/agents`：本次装配加载的自定义子 Agent 与加载告警。

        列表来自 `AgentBundle`，不再重扫目录：deepagents 在构图时静态编译 subagents，
        重新扫描只会显示一份「并未生效」的清单。改定义后需 `/model` 重建或重启。
        """
        if argument is not None:
            print_error("用法：/agents")
            return

        print_agents(
            self.bundle.subagents,
            warnings=self.bundle.subagent_warnings,
            user_agents=self.paths.user_agents,
            project_agents=self.paths.project_agents,
        )

    async def _show_rag(self, argument: str | None) -> None:
        """`/rag`：不带参数看配置；带问题时用纯客户端试检索，不经 Agent 图。"""
        # 与 MCP 服务端同一策略：每次重读配置，改完 `~/.gaca/config.json` 无需重启会话。
        get_settings.cache_clear()
        settings = get_settings()
        try:
            client = build_rag_client(settings)
        except RagConfigError as exc:
            print_rag_status(None, enabled=True, problem=str(exc))
            return

        if not argument:
            print_rag_status(client, enabled=settings.rag_enabled)
            return
        if client is None:
            print_rag_status(None, enabled=False)
            return

        self.spinner.start("Searching knowledge base…")
        try:
            result = await asyncio.to_thread(client.search, argument)
        except RagError as exc:
            self.spinner.stop()
            print_error(str(exc))
            return
        self.spinner.stop()
        print_rag_result(result)

    # ---------- 主循环 ----------

    async def loop(self) -> None:
        while True:
            try:
                # 输入行在交互终端下接管按键做命令补全；非交互时退回普通 input。
                line = read_line(COMMANDS).strip()
            except (EOFError, KeyboardInterrupt):
                console.print()
                break
            if not line:
                continue
            if line == "/":
                spec = self._pick_command()
                if spec is None:
                    continue
                line = spec.usage.split(" ", 1)[0]
            if line.startswith("/"):
                if not await self._run_command(line):
                    break
                continue
            await self.ask(line)

        console.print("[dim]★ Goodbye.[/]")

    def _pick_command(self) -> CommandSpec | None:
        """输入 `/` 时列出全部命令；返回选中的定义，Esc 返回 None。"""
        choices = [Choice(spec.usage, spec.summary) for spec in COMMANDS]
        index = select("可用命令", choices)
        return None if index is None else COMMANDS[index]

    async def _run_command(self, line: str) -> bool:
        """返回 False 表示退出 REPL。"""
        command = parse_command(line)
        if command.kind == "exit":
            return False
        if command.kind == "help":
            console.print(HELP_TEXT)
            return True
        if command.kind == "new":
            await self.new_session()
            return True
        if command.kind == "resume":
            await self.resume_session()
            return True
        if command.kind == "memory":
            self._show_memory()
            return True
        if command.kind == "skills":
            await self._show_skills(command.argument)
            return True
        if command.kind == "agents":
            await self._show_agents(command.argument)
            return True
        if command.kind == "exec":
            self._show_exec()
            return True
        if command.kind == "mcp":
            self._show_mcp()
            return True
        if command.kind == "rag":
            await self._show_rag(command.argument)
            return True
        if command.kind == "model":
            await self.switch_model(command.argument)
            return True
        print_error(f"未知命令：{command.raw}（输入 /help 查看可用命令）")
        return True

    # ---------- 单轮对话 ----------

    async def ask(self, line: str) -> None:
        pre_turn_id = await self._pre_turn_id()
        if self.pending_redo == _REDO_EMPTY:
            # 首轮就失败：没有可回退的检查点，直接删掉这个 thread 重来。
            await self.saver.adelete_thread(self.thread_id)
            self.pending_redo = None
        config = self._thread_config()
        await self.store.touch(self.thread_id, model=self.bundle.label, preview=line)

        console.print()
        if self.trace:
            print_user_input(line)
        try:
            await self._consume({"messages": [HumanMessage(content=line)]}, config)
        except ProviderConfigError as exc:
            self._fail(str(exc), pre_turn_id)
        except KeyboardInterrupt:
            # 正在跑的命令先终止进程树，否则 Ctrl+C 只是放弃等待、子进程仍在后台。
            if self.bundle.exec_backend is not None:
                self.bundle.exec_backend.cancel()
                self._fail("已中断本轮生成，正在执行的命令已终止；下一轮从本轮之前继续。", pre_turn_id)
            else:
                self._fail("已中断本轮生成；下一轮从本轮之前继续。", pre_turn_id)
        except Exception as exc:  # noqa: BLE001 - 网络或供应商错误不该终止整个会话
            self._fail(f"请求失败：{exc}", pre_turn_id)
        else:
            console.print("\n")
            self.pending_redo = None
            await self.store.touch(self.thread_id, model=self.bundle.label)

    def _fail(self, message: str, pre_turn_id: str | None) -> None:
        console.print()
        print_error(message)
        # 回退语义：下一条输入从本轮开始前分叉，本轮消息不进入后续上下文。
        self.pending_redo = pre_turn_id or _REDO_EMPTY

    async def _resume_pending(self) -> None:
        """上次进程被强制中断：不注入新输入，先把挂起的节点跑完。

        不能直接分叉到 `parent_config`：若中断发生在「模型已产出工具调用、工具尚未执行」，
        回退会让历史里留下没有结果的工具调用，下一次请求直接 400。
        """
        config = self._thread_config()
        state = await self.bundle.agent.aget_state(config)
        parent_id = _config_checkpoint_id(getattr(state, "parent_config", None))

        console.print()
        try:
            await self._consume(None, config)
        except Exception as exc:  # noqa: BLE001
            console.print()
            print_error(f"未能续接上次未完成的一轮：{exc}")
            # 续接失败才回退到本轮之前；本轮完全没有检查点时只能弃用这个 thread。
            self.pending_redo = parent_id or _REDO_EMPTY
            return
        console.print("\n")
        self.pending_redo = None

    async def _consume(self, agent_input: Any, config: RunnableConfig) -> None:
        """跑一轮直到图真正停下：先流式消费，再处理审批中断。

        HITL 中断不会作为 `stream_mode` 的事件出现，只能读 `aget_state().interrupts`；
        有挂起的 `execute` 就弹审批，并用 `Command(resume=...)`（批准或拒绝）继续。

        MCP 服务端主动索要输入（`mcp_elicitation`）没有 `action_requests`，`pending_approvals`
        返回空，若直接返回会让 REPL 静默挂在中断上；这里统一自动拒绝并提示。
        """
        await self._stream(agent_input, config)
        while True:
            state = await self.bundle.agent.aget_state(config)
            requests = pending_approvals(state.interrupts)
            if requests:
                await self._stream(review(requests), config)
                continue
            tools = pending_elicitations(state.interrupts)
            if tools:
                print_info(f"MCP 工具 {', '.join(tools)} 请求输入，已自动拒绝（当前版本无交互界面）。")
                await self._stream(decline_elicitations(state.interrupts), config)
                continue
            return

    async def _stream(self, agent_input: Any, config: RunnableConfig) -> None:
        # trace 模式下由 TraceRenderer 统一输出（含最终回答），不再走块渲染。
        trace = TraceRenderer() if self.trace else None
        # trace 模式本身一直在输出，再叠一个 spinner 只会互相打架。
        busy = None if trace is not None else self.spinner
        printer = None if trace is not None else _Printer(busy)
        echo = None if trace is not None else _ExecEcho(printer, busy)
        tool_names: dict[str, str] = {}
        if busy is not None:
            busy.start("boondoggling")
        # 多模式时每项是 (mode, payload)；模型的类型存根没覆盖这个重载，显式标注。
        stream = cast(
            "AsyncIterator[tuple[str, Any]]",
            self.bundle.agent.astream(
                agent_input,
                config=config,
                # custom：`execute` 通过 `get_stream_writer()` 推的命令输出增量。
                stream_mode=["messages", "tools", "custom"],
                # 每步落盘：进程被杀也能续接，代价是略慢。
                durability="sync",
            ),
        )
        try:
            async for mode, payload in stream:
                if mode == "messages":
                    chunk, meta = payload
                    if trace is not None:
                        if _is_main_model_chunk(chunk, meta):
                            trace.on_model_chunk(chunk, meta)
                    elif printer is not None:
                        printer.feed(chunk, meta)
                elif mode == "tools":
                    if trace is not None:
                        trace.on_tool_event(payload)
                    else:
                        # 工具行之前先收尾已生成的文本，避免顺序颠倒。
                        if printer is not None:
                            printer.flush()
                        if busy is not None:
                            busy.stop()
                        _handle_tool_event(payload, tool_names)
                        if busy is not None:
                            busy.start(_busy_text(payload))
                elif mode == "custom":
                    if trace is not None:
                        trace.on_exec_output(payload)
                    elif echo is not None:
                        echo.feed(payload)
        finally:
            if echo is not None:
                echo.flush()
            if busy is not None:
                busy.stop()
            if printer is not None:
                # 异常中断也要把已生成的部分打出来，和逐 token 流式时一致。
                printer.flush()
        if trace is not None:
            trace.finish()

    async def _pre_turn_id(self) -> str | None:
        """本轮开始前的检查点 id；空会话为 None。"""
        if self.pending_redo == _REDO_EMPTY:
            return None
        if self.pending_redo:
            return self.pending_redo
        state = await self.bundle.agent.aget_state(self._thread_config())
        return _checkpoint_id(state)

    def _thread_config(self) -> RunnableConfig:
        configurable: dict[str, Any] = {"thread_id": self.thread_id}
        if self.pending_redo and self.pending_redo != _REDO_EMPTY:
            # 指定 checkpoint_id 即从该点分叉，等价于丢弃上一轮的消息。
            configurable["checkpoint_id"] = self.pending_redo
        return {"configurable": configurable}


def _checkpoint_id(state: Any) -> str | None:
    return _config_checkpoint_id(getattr(state, "config", None))


def _config_checkpoint_id(config: Any) -> str | None:
    if not isinstance(config, dict):
        return None
    configurable = config.get("configurable") or {}
    return configurable.get("checkpoint_id")


def _is_main_model_chunk(chunk: Any, meta: dict[str, Any]) -> bool:
    """只放行主图模型节点的 token。

    messages 流会同时推送：
    - tools 节点与子 agent 的 `ToolMessage`（最终结果，不是待打印的 token）
    - 中间件节点与嵌套图（子 agent）的模型输出
    - 节点收尾时整条消息的重放（与 token 重复）
    """
    if not isinstance(chunk, AIMessageChunk):
        return False
    if meta.get("langgraph_node") != "model":
        return False
    ns = str(meta.get("langgraph_checkpoint_ns") or "")
    return "|" not in ns


def _busy_text(payload: Any) -> str:
    """工具事件之后该显示的等待提示：工具开始时点名，其余回到等模型。"""
    if isinstance(payload, dict) and payload.get("event") == "tool-started":
        return f"running {payload.get('tool_name') or 'tool'}"
    return "boondoggling"


class _ExecEcho:
    """把 `custom` 流的命令输出增量按行打成缩进的灰行。

    输出与模型文本争同一段终端：落屏前先收尾模型缓冲，每行前后暂停/恢复等待提示，
    避免 spinner 与输出行互相覆盖。
    """

    def __init__(self, printer: _Printer | None, busy: Spinner | None) -> None:
        self._printer = printer
        self._busy = busy
        self._pending = ""

    def feed(self, payload: Any) -> None:
        if not isinstance(payload, dict) or payload.get("kind") != "exec-output":
            return
        delta = payload.get("delta")
        if not isinstance(delta, str) or not delta:
            return
        self._pending += delta
        while "\n" in self._pending:
            line, self._pending = self._pending.split("\n", 1)
            self._emit(line)

    def flush(self) -> None:
        """命令结束时最后一行可能没有换行符，收尾时补打。"""
        if self._pending:
            self._emit(self._pending)
            self._pending = ""

    def _emit(self, text: str) -> None:
        if self._printer is not None:
            self._printer.flush()
        if self._busy is not None:
            self._busy.stop()
        print_exec_output(text)
        if self._busy is not None:
            self._busy.start("running execute")


def _handle_tool_event(payload: Any, names: dict[str, str]) -> None:
    """`tools` 流的事件；只打印开始与失败，输出增量太吵不展示。"""
    if not isinstance(payload, dict):
        return
    event = payload.get("event")
    call_id = str(payload.get("tool_call_id") or "")
    if event == "tool-started":
        name = str(payload.get("tool_name") or "tool")
        if call_id:
            names[call_id] = name
        print_tool_start(name, _tool_detail(payload.get("input")))
    elif event == "tool-error":
        # tool-error 事件不带 tool_name，按 tool_call_id 关联开始时记下的名字。
        print_tool_error(names.get(call_id, "tool"), str(payload.get("message") or "未知错误"))


def _tool_detail(payload: Any) -> str:
    if not isinstance(payload, dict):
        return ""
    for key in DETAIL_KEYS:
        value = payload.get(key)
        if isinstance(value, str) and value:
            return value
    return ""
