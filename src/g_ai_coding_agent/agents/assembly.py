"""智能体装配：把模型、checkpointer 与 deepagents 装配成可运行图。

本包内 `assembly.py` 与 `memory.py` 是仅有的 `deepagents` 导入点，`cli/` 只依赖本包。
规格见 `docs/specs/001-agent-core.md`、`006-session-memory.md`、`007-workspace-filesystem.md`、
`008-memory.md` 与 `009-directory-layout.md`。
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

from deepagents import FilesystemPermission, create_deep_agent
from deepagents.backends import CompositeBackend, FilesystemBackend
from deepagents.backends.protocol import BackendProtocol, LsResult
from langchain_core.language_models import BaseChatModel
from langchain_core.tools import BaseTool
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph.state import CompiledStateGraph
from langgraph.store.base import BaseStore

from g_ai_coding_agent.config import RuntimePaths, Settings, get_settings, resolve_runtime_paths
from g_ai_coding_agent.config.defaults import DEFAULT_APPROVAL, EXECUTE_TIMEOUT_SECONDS
from g_ai_coding_agent.llm import build_chat_model, resolve_model
from g_ai_coding_agent.runtime import Executor, ResolvedExecutor, resolve_executor
from g_ai_coding_agent.tools.memory import build_remember_tool

from .memory import (
    GLOBAL_MEMORY_VIRTUAL_DIR,
    MEMORY_VIRTUAL_DIR,
    GacaMemoryMiddleware,
    ensure_memory_layout,
    memory_plan,
)
from .sandbox import LOGS_VIRTUAL_DIR, SandboxExecBackend, build_execute_interrupt_on

logger = logging.getLogger(__name__)

__all__ = [
    "DEFAULT_SYSTEM_PROMPT",
    "AgentBuildError",
    "AgentBundle",
    "build_agent",
]

_BASE_SYSTEM_PROMPT = """你是一个本地运行的 AI 编程智能体。

- 工作区是虚拟根 `/`（启动时会打印它在宿主机上的真实路径）。缺省就是用户启动 gaca 的目录；
  用户用 `gaca -w <目录>` 启动时，工作区是那个目录。新建项目、脚手架产物都建在工作区里，
  不要把项目写到工作区之外，也不要写进 `~/.gaca` 状态目录（那里只放配置、会话库与记忆，
  对用户不可见）。
  用文件工具（ls / read_file / write_file / edit_file / delete / glob / grep）
  读写其中的文件与子目录；`delete` 可删除文件，也可递归删除目录。
- 工作区可能已有内容，动手前先 `ls` 看清现状。不要主动预建空目录或占位文件；等用户说明
  要做什么项目，再按需求建对应的目录结构与文件。
- 工作区只放用户要的产物：不要在里面留日志、缓存或临时脚本（例如 `.gaca-create.log`）。
  命令的完整输出由平台自动存到 `/logs/`；其他临时文件也写 `/logs/`，用完及时删除。
- 展示目录内容时用树状结构：一个条目一行，用 `├──` / `└──` 连接；不要照抄工具返回的
  带引号方括号的列表，也不要压成一行空格分隔。`ls` 一次只列一层，需要看子目录再调用一次。
{execution}
- 长期记忆分两层：
  - `/global-memory/`：跨项目复用。`SOUL.md`（身份与语气）只读，`USER.md`（用户画像）可写。
  - `/memory/`：跟随当前项目。`AGENTS.md`（工作规则）、`TOOLS.md`（工具经验）、
    `MEMORY.md`（长期结论）与按天的 `notes/`。
  零散记录用 `remember` 工具；稳定结论用 `edit_file` 写进 `/memory/MEMORY.md`，
  跨项目通用的用户偏好写 `/global-memory/USER.md`。
- 回答用中文，命令、路径、代码保持原文。"""

_EXECUTION_SECTION = """- 可以执行命令（`execute`），工作目录就是工作区根（执行环境里的真实路径：{workdir}），
  直接用相对路径，如 `npm install`、`npm run build`、`pytest`。
  - 文件工具里的虚拟路径 `/src/App.vue` 在 shell 里对应 `./src/App.vue`，不要写成 `/src/App.vue`。
  - `/memory/`、`/global-memory/`、`/logs/` 在 shell 里不可达，只能通过文件工具读写。
  - 命令能访问宿主机，绝对路径一旦越出工作区会触发人工审批，所以命令产生的中间文件都放在
    当前目录下（用完删除），不要用 `/tmp`。
  - 执行环境没有终端，不能交互。生成项目必须带非交互参数：
    - Vite：`npm create vite@latest my-app -- --template vue`
    - Next.js：`npx create-next-app@latest my-app --ts --eslint --app --no-src-dir --use-npm`
    - 其余脚手架同理；拿不准时补 `</dev/null` 兜底。
  - 安装依赖加 `--yes` / `-y`。命令默认超时 120 秒，`npm install` 这类长任务显式传
    `timeout=600`。
  - 输出可能很长：超过 10 万字符会被截断，平台会把完整输出保存到 `/logs/` 并在结果里给出
    文件名，用 `read_file` 分段查看。不要自己往工作区里重定向日志，也不要留 `.gaca-*.log`
    这类临时文件。"""

_NO_EXECUTION = (
    "- 工作区以外的路径会被拒绝；本阶段没有命令执行工具（execute），"
    "需要跑代码时说明原因，不要反复重试。"
)

_MCP_SECTION = """
- 另有第三方 MCP 服务提供的工具，可直接调用（清单见 `/mcp`）。
  它们运行在独立的 MCP 进程或远程服务里，操作不落工作区；
  返回的文件路径、截图位置等照实引用，不要自行改写。"""

_RAG_SECTION = """
- 另有企业知识库检索工具（清单见 `/mcp`，`/rag` 可查看配置）：一个查文档原文，一个列出可用知识库。
  涉及公司规范、内部文档、产品资料时先检索再回答，不要凭印象作答；
  引用时标出文档名与章节。检索不到就说明没有命中，不要编造内容；
  结果里 `_` 前缀的字段是内部字段，不要引用。"""

#: 未启用执行时的提示词（`GAI_EXECUTOR=off` 或装配了自定义后端）。
DEFAULT_SYSTEM_PROMPT = _BASE_SYSTEM_PROMPT.format(execution=_NO_EXECUTION)


def _system_prompt(workdir: str | None, *, mcp: bool = False, rag: bool = False) -> str:
    """启用执行时把命令工作目录与 shell 约定写进提示；否则退回纯文件模式的说明。

    MCP 与知识库两段在 `format()` 之后拼接，避免用户文案里的 `{` 被当成模板占位符。
    """
    if workdir is None:
        prompt = DEFAULT_SYSTEM_PROMPT
    else:
        prompt = _BASE_SYSTEM_PROMPT.format(execution=_EXECUTION_SECTION.format(workdir=workdir))
    if mcp:
        prompt += _MCP_SECTION
    if rag:
        prompt += _RAG_SECTION
    return prompt


#: 全局身份与语气只由用户维护；精确到文件名，不能用通配符（会误伤目录删除）。
SOUL_DENY = FilesystemPermission(
    operations=["write"],
    paths=[f"{GLOBAL_MEMORY_VIRTUAL_DIR}/SOUL.md"],
    mode="deny",
)


class AgentBuildError(RuntimeError):
    """智能体装配失败（非配置类错误）。"""


@dataclass(frozen=True, slots=True)
class AgentBundle:
    """装配结果：可运行图 + 模型 + 展示用的 `provider:model` 标签 + 执行器状态。"""

    agent: CompiledStateGraph[Any, Any, Any, Any]
    model: BaseChatModel
    label: str
    #: 命令执行器的解析结果；`GAI_EXECUTOR=off` 或环境不可用时 `status.kind` 为 `off`。
    sandbox: ResolvedExecutor | None = None
    #: 执行后端句柄；CLI 用它终止正在运行的命令（`GAI_EXECUTOR=off` 时为 None）。
    execution: SandboxExecBackend | None = None


def _protect_session_db(paths: RuntimePaths) -> list[FilesystemPermission]:
    """会话库万一被 `GAI_SESSION_DB` 指回工作区时，禁止智能体读写。

    默认会话库落在状态目录，本函数通常返回空表；保留兜底是因为显式配置可以绕开默认值。
    只列精确文件名：deepagents 对首段含通配符的 deny 规则会保守判定为「可匹配任意位置」，
    进而拦掉所有目录删除（`/sessions.db*` 会让 `delete("/任何目录")` 失败）。
    """
    db = paths.session_db
    if db is None:
        return []
    root = paths.workspace_root
    if not db.is_relative_to(root) or db == root:
        return []
    relative = db.relative_to(root).as_posix()
    deny = [f"/{relative}"]
    deny += [f"/{relative}{suffix}" for suffix in ("-wal", "-shm", "-journal")]
    return [FilesystemPermission(operations=["read", "write"], paths=deny, mode="deny")]


def _memory_parts(
    settings: Settings, paths: RuntimePaths, backend: BackendProtocol
) -> tuple[list[BaseTool], list[Any], list[str] | None]:
    """按配置装配记忆：播种骨架、构造 remember 工具、记忆中间件与注入源。"""
    if not settings.memory_enabled:
        return [], [], None
    try:
        ensure_memory_layout(paths)
    except OSError as exc:
        logger.warning("记忆目录初始化失败，本轮不注入记忆：%s", exc)
        return [], [], None

    sections = memory_plan(date.today())
    middleware = [GacaMemoryMiddleware(backend=backend, sections=sections)]
    return (
        [build_remember_tool(paths.project_memory)],
        middleware,
        [section.path for section in sections],
    )


class _WorkspaceBackend(CompositeBackend):
    """根目录只列工作区自身条目；记忆与日志挂载点仍可按虚拟路径读写。

    `CompositeBackend.ls("/")` 会把每个路由前缀当成根下的一项，智能体据此会以为
    工作区里真有 `memory/`、`global-memory/`、`logs/` 这些目录，进而在整理目录时误删或误判。
    记忆内容由中间件自动注入，日志路径由 `execute` 直接给出，都不依赖 `ls` 发现，
    因此根列表不列这些路由。
    """

    def ls(self, path: str) -> LsResult:
        if path == "/":
            return self._coerce_ls_result(self.default.ls(path))
        return super().ls(path)

    async def als(self, path: str) -> LsResult:
        if path == "/":
            return self._coerce_ls_result(await self.default.als(path))
        return await super().als(path)


def _build_backend(
    paths: RuntimePaths,
    *,
    executor: Executor | None = None,
    timeout: int = 120,
) -> _WorkspaceBackend:
    """工作区做默认根，两层记忆与命令日志按虚拟前缀路由到状态目录。

    有执行器时默认根换成 `SandboxExecBackend`：文件方法仍落宿主机工作区，
    只是多出 `execute`（`supports_execution()` 因此为 True）。
    """
    default: FilesystemBackend
    if executor is None:
        default = FilesystemBackend(root_dir=str(paths.workspace_root), virtual_mode=True)
    else:
        default = SandboxExecBackend(
            str(paths.workspace_root),
            executor=executor,
            timeout=timeout,
            logs_dir=paths.logs_dir,
        )
    return _WorkspaceBackend(
        default=default,
        routes={
            f"{MEMORY_VIRTUAL_DIR}/": FilesystemBackend(
                root_dir=str(paths.project_memory), virtual_mode=True
            ),
            f"{GLOBAL_MEMORY_VIRTUAL_DIR}/": FilesystemBackend(
                root_dir=str(paths.global_memory), virtual_mode=True
            ),
            f"{LOGS_VIRTUAL_DIR}/": FilesystemBackend(
                root_dir=str(paths.logs_dir), virtual_mode=True
            ),
        },
    )


def build_agent(
    name: str | None = None,
    *,
    checkpointer: BaseCheckpointSaver | None,
    settings: Settings | None = None,
    paths: RuntimePaths | None = None,
    backend: BackendProtocol | None = None,
    store: BaseStore | None = None,
    sandbox: ResolvedExecutor | None = None,
    mcp_tools: Sequence[BaseTool] | None = None,
) -> AgentBundle:
    """按模型名装配 deepagent。

    - `name`：别名 / `provider:model` / None，解析规则同 `llm.resolve_model`
    - `checkpointer`：会话持久化，`thread_id` 为会话键；传 None 则无多轮
    - `paths`：`RuntimePaths`；留空按默认规则推导（工作区是启动目录）
    - `backend`：留空装配「工作区 + 两层记忆」的 `CompositeBackend`
    - `store`：跨会话记忆入口，本阶段固定 None，预留给后续接入
    - `sandbox`：沿用上一次的解析结果（`/model` 重建时用），留空则按配置探测
    - `mcp_tools`：`mcps` 层预取的第三方 MCP 工具，直接并进工具表

    记忆与命令执行仅在默认 `backend=None` 时启用：显式传入的后端不一定有记忆路由，
    也不保证能执行命令。`/model` 重建 agent 时沿用同一个 `paths` 与 `sandbox`，
    避免重复探测 wsl / docker。MCP 工具（含内置知识库服务）独立于后端，总是并入。

    `ProviderConfigError` 原样上抛，供 CLI 提示「运行 `gaca init`」。
    """
    settings = settings or get_settings()
    provider, model_id = resolve_model(name, settings=settings)
    model = build_chat_model(name, settings=settings)

    permissions: list[FilesystemPermission] | None = None
    tools: list[BaseTool] = []
    middleware: list[Any] = []
    memory_sources: list[str] | None = None
    interrupt_on: dict[str, Any] | None = None
    workdir: str | None = None
    sandbox_state: ResolvedExecutor | None = None
    execution: SandboxExecBackend | None = None

    if backend is None:
        paths = paths or resolve_runtime_paths(settings=settings, workspace_arg=None)
        sandbox_state = sandbox or resolve_executor(settings, paths)
        executor = sandbox_state.executor
        permissions = _protect_session_db(paths)
        if executor is not None:
            if permissions:
                raise AgentBuildError(
                    "GAI_SESSION_DB 指向工作区内，启用命令执行时不支持"
                    "（工作区内的权限规则无法与执行后端共存）；"
                    "请把会话库移出工作区，或设 GAI_EXECUTOR=off。"
                )
            # subprocess(cwd=...) 要求目录已存在；纯文件模式靠首次 write_file 自动创建。
            paths.workspace_root.mkdir(parents=True, exist_ok=True)
        backend = _build_backend(
            paths,
            executor=executor,
            timeout=int(settings.execute_timeout_seconds or EXECUTE_TIMEOUT_SECONDS),
        )
        # 显式传入的后端不保证带执行能力，只有这里自建时才把句柄带回 CLI。
        if isinstance(backend.default, SandboxExecBackend):
            execution = backend.default
        tools, middleware, memory_sources = _memory_parts(settings, paths, backend)
        if memory_sources is not None:
            permissions.append(SOUL_DENY)
        if executor is not None:
            interrupt_on = build_execute_interrupt_on(
                workdir=executor.workdir,
                approval=settings.execute_approval or DEFAULT_APPROVAL,
            )
            workdir = executor.workdir

    # 知识库工具经内置 MCP 服务 rag 提供，与后端无关，`/model` 重建时自动带上；未启用时为空表。
    all_tools = [*tools, *(mcp_tools or ())]
    system_prompt = _system_prompt(
        workdir, mcp=bool(mcp_tools), rag=settings.rag_enabled
    )

    try:
        agent = create_deep_agent(
            model=model,
            system_prompt=system_prompt,
            checkpointer=checkpointer,
            backend=backend,
            permissions=permissions,
            tools=all_tools or None,
            middleware=middleware,
            interrupt_on=interrupt_on,
            # 传 memory 让内置 MemoryMiddleware 占住 prompt-caching 之后的尾部位，
            # 再由同名的自定义中间件按名替换；不传的话落点会提前。
            memory=memory_sources,
            store=store,
            name="gaca",
            debug=settings.debug,
        )
    except Exception as exc:
        raise AgentBuildError(f"智能体装配失败：{exc}") from exc

    return AgentBundle(
        agent=agent,
        model=model,
        label=f"{provider}:{model_id}",
        sandbox=sandbox_state,
        execution=execution,
    )
