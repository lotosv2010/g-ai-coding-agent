"""智能体装配：把模型、checkpointer 与 deepagents 装配成可运行图。

`cli/` 只依赖本包。装配产物是「工作区 + 两层记忆 + 命令日志」的 `CompositeBackend`，
配合模型、中间件与工具构成一个 deepagent；执行能力由可选的执行器决定。
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

from deepagents import FilesystemPermission, SubAgent, create_deep_agent
from deepagents.backends import CompositeBackend, FilesystemBackend
from deepagents.backends.protocol import BackendProtocol, LsResult
from langchain_core.language_models import BaseChatModel
from langchain_core.tools import BaseTool
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph.state import CompiledStateGraph
from langgraph.store.base import BaseStore

from g_ai_coding_agent import prompts
from g_ai_coding_agent.config import RuntimePaths, Settings, get_settings, resolve_runtime_paths
from g_ai_coding_agent.config.defaults import DEFAULT_APPROVAL, EXECUTE_TIMEOUT_SECONDS
from g_ai_coding_agent.llm import build_chat_model, resolve_model
from g_ai_coding_agent.runtime import Executor, ResolvedExecutor, resolve_executor
from g_ai_coding_agent.tools.memory import build_remember_tool

from .exec_backend import LOGS_VIRTUAL_DIR, CommandExecBackend, build_execute_interrupt_on
from .memory import (
    GLOBAL_MEMORY_VIRTUAL_DIR,
    MEMORY_VIRTUAL_DIR,
    GacaMemoryMiddleware,
    ensure_memory_layout,
    memory_plan,
)
from .skills import (
    BUILTIN_SKILLS_VIRTUAL_DIR,
    PROJECT_SKILLS_VIRTUAL_DIR,
    SKILLS_SOURCES,
    USER_SKILLS_VIRTUAL_DIR,
    builtin_skills_dir,
)
from .subagents import SubAgentEntry, load_subagent_specs

logger = logging.getLogger(__name__)

#: 压缩历史、大工具结果与 blob 的虚拟挂载点；落到状态目录下的 `artifacts/`。
ARTIFACTS_VIRTUAL_DIR = "/artifacts"

__all__ = [
    "DEFAULT_SYSTEM_PROMPT",
    "AgentBuildError",
    "AgentBundle",
    "build_agent",
]

#: 未启用执行时的提示词（`GAI_EXECUTOR=off` 或装配了自定义后端）。
DEFAULT_SYSTEM_PROMPT = prompts.render(
    prompts.load("system"), execution=prompts.load("no_execution")
)


def _system_prompt(workdir: str | None, *, mcp: bool = False, rag: bool = False) -> str:
    """启用执行时把命令工作目录与 shell 约定写进提示；否则退回纯文件模式的说明。

    模板来自 `prompts/` 包（用户可在 `~/.gaca/prompts/` 覆盖），替换一律用
    `prompts.render()` 的显式 `str.replace`，不走 `str.format()`——模板是可编辑文本，
    正文里的 `{` 不该被当成占位符。MCP 与知识库两段用换行拼接，继续沿用同一条列表。
    """
    execution = (
        prompts.load("no_execution")
        if workdir is None
        else prompts.render(prompts.load("execution"), workdir=workdir)
    )
    parts = [prompts.render(prompts.load("system"), execution=execution)]
    if mcp:
        parts.append(prompts.load("mcp"))
    if rag:
        parts.append(prompts.load("rag"))
    return "\n".join(parts)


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
    exec_status: ResolvedExecutor | None = None
    #: 执行后端句柄；CLI 用它终止正在运行的命令（`GAI_EXECUTOR=off` 时为 None）。
    exec_backend: CommandExecBackend | None = None
    #: 装配用的后端；`/skills` 经它读取三个技能来源（与模型看到的清单同源）。
    backend: BackendProtocol | None = None
    #: 本次装配加载的自定义子 Agent；`/agents` 直接展示。
    subagents: tuple[SubAgentEntry, ...] = ()
    #: 子 Agent 定义文件的加载告警（逐文件跳过，不影响会话启动）。
    subagent_warnings: tuple[str, ...] = ()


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
    """根目录只列工作区自身条目；记忆、日志与产物挂载点仍可按虚拟路径读写。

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
    """工作区做默认根，两层记忆、命令日志与产物按虚拟前缀路由到状态目录。

    有执行器时默认根换成 `CommandExecBackend`：文件方法仍落宿主机工作区，
    只是多出 `execute`（`supports_execution()` 因此为 True）。

    `artifacts_root` 必须显式指向 `/artifacts/`：它默认是 `"/"`，会让压缩历史
    （`conversation_history/`）、大工具结果（`large_tool_results/`）与 blob
    （`blobs/`）三个前缀全部落进工作区根，违反「工作区只放用户产物」。
    """
    default: FilesystemBackend
    if executor is None:
        default = FilesystemBackend(root_dir=str(paths.workspace_root), virtual_mode=True)
    else:
        default = CommandExecBackend(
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
            f"{ARTIFACTS_VIRTUAL_DIR}/": FilesystemBackend(
                root_dir=str(paths.artifacts_dir), virtual_mode=True
            ),
            # 三个技能来源用独立路由而不是拼进工作区：内置目录随包，用户/项目目录在
            # `~/.gaca` 与 `.gaca/` 下，都不该出现在工作区的 `ls /` 里。
            f"{BUILTIN_SKILLS_VIRTUAL_DIR}/": FilesystemBackend(
                root_dir=str(builtin_skills_dir()), virtual_mode=True
            ),
            f"{USER_SKILLS_VIRTUAL_DIR}/": FilesystemBackend(
                root_dir=str(paths.user_skills), virtual_mode=True
            ),
            f"{PROJECT_SKILLS_VIRTUAL_DIR}/": FilesystemBackend(
                root_dir=str(paths.project_skills), virtual_mode=True
            ),
        },
        artifacts_root=ARTIFACTS_VIRTUAL_DIR,
    )


def build_agent(
    name: str | None = None,
    *,
    checkpointer: BaseCheckpointSaver | None,
    settings: Settings | None = None,
    paths: RuntimePaths | None = None,
    backend: BackendProtocol | None = None,
    store: BaseStore | None = None,
    exec_status: ResolvedExecutor | None = None,
    mcp_tools: Sequence[BaseTool] | None = None,
) -> AgentBundle:
    """按模型名装配 deepagent。

    - `name`：别名 / `provider:model` / None，解析规则同 `llm.resolve_model`
    - `checkpointer`：会话持久化，`thread_id` 为会话键；传 None 则无多轮
    - `paths`：`RuntimePaths`；留空按默认规则推导（工作区是启动目录）
    - `backend`：留空装配「工作区 + 两层记忆」的 `CompositeBackend`
    - `store`：跨会话记忆入口，本阶段固定 None，预留给后续接入
    - `exec_status`：沿用上一次的解析结果（`/model` 重建时用），留空则按配置探测
    - `mcp_tools`：`mcps` 层预取的第三方 MCP 工具，直接并进工具表

    记忆与命令执行仅在默认 `backend=None` 时启用：显式传入的后端不一定有记忆路由，
    也不保证能执行命令。`/model` 重建 agent 时沿用同一个 `paths` 与 `exec_status`，
    避免重复探测 docker。MCP 工具（含内置知识库服务）独立于后端，总是并入。

    `ProviderConfigError` 原样上抛，供 CLI 提示「运行 `gaca init`」。
    """
    settings = settings or get_settings()
    provider, model_id = resolve_model(name, settings=settings)
    model = build_chat_model(name, settings=settings)

    permissions: list[FilesystemPermission] | None = None
    tools: list[BaseTool] = []
    middleware: list[Any] = []
    memory_sources: list[str] | None = None
    skills_sources: list[str] | None = None
    interrupt_on: dict[str, Any] | None = None
    workdir: str | None = None
    resolved_status: ResolvedExecutor | None = None
    exec_backend: CommandExecBackend | None = None
    subagent_specs: list[SubAgent] = []
    subagent_entries: tuple[SubAgentEntry, ...] = ()
    subagent_warnings: tuple[str, ...] = ()

    if backend is None:
        paths = paths or resolve_runtime_paths(settings=settings, workspace_arg=None)
        resolved_status = exec_status or resolve_executor(settings, paths)
        executor = resolved_status.executor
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
        if isinstance(backend.default, CommandExecBackend):
            exec_backend = backend.default
        tools, middleware, memory_sources = _memory_parts(settings, paths, backend)
        if memory_sources is not None:
            permissions.append(SOUL_DENY)
        # 三条技能路由由本函数注册，所以来源列表也只在这里给：显式传入的后端未必有
        # `/skills/*`，交过去只会得到一串「源目录不存在」的加载告警。
        skills_sources = list(SKILLS_SOURCES)
        if executor is not None:
            interrupt_on = build_execute_interrupt_on(
                workdir=executor.workdir,
                approval=settings.execute_approval or DEFAULT_APPROVAL,
            )
            workdir = executor.workdir
        # 子 Agent 在构图时静态编译，改定义要 `/model` 重建才生效。`tools` 字段按名映射到
        # 当前工具表（记忆工具 + MCP 工具），所以必须在 `_memory_parts` 之后加载。
        subagent_specs, subagent_entries, subagent_warnings = load_subagent_specs(
            paths, tools=[*tools, *(mcp_tools or ())], backend=backend
        )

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
            # 三个来源按「内置 → 用户 → 项目」排列，同名技能后者覆盖前者。
            # 技能内容按 thread 缓存在 state 的 `skills_metadata`，改完要 `/skills reload`。
            skills=skills_sources,
            # 两层自定义子 Agent；不传时才只有 deepagents 自动注入的 general-purpose。
            subagents=subagent_specs or None,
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
        exec_status=resolved_status,
        exec_backend=exec_backend,
        backend=backend,
        subagents=subagent_entries,
        subagent_warnings=subagent_warnings,
    )


