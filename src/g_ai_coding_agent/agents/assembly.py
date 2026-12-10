"""智能体装配：把模型、checkpointer 与 deepagents 装配成可运行图。

本包内 `assembly.py` 与 `memory.py` 是仅有的 `deepagents` 导入点，`cli/` 只依赖本包。
规格见 `docs/specs/001-agent-core.md`、`006-session-memory.md`、`007-workspace-filesystem.md`、
`008-memory.md` 与 `009-directory-layout.md`。
"""

from __future__ import annotations

import logging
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
from g_ai_coding_agent.llm import build_chat_model, resolve_model
from g_ai_coding_agent.tools.memory import build_remember_tool

from .memory import (
    GLOBAL_MEMORY_VIRTUAL_DIR,
    MEMORY_VIRTUAL_DIR,
    GacaMemoryMiddleware,
    ensure_memory_layout,
    memory_plan,
)

logger = logging.getLogger(__name__)

__all__ = [
    "DEFAULT_SYSTEM_PROMPT",
    "AgentBuildError",
    "AgentBundle",
    "build_agent",
]

DEFAULT_SYSTEM_PROMPT = """你是一个本地运行的 AI 编程智能体。

- 工作区是虚拟根 `/`（启动时会打印它在宿主机上的真实路径）。用文件工具
  （ls / read_file / write_file / edit_file / delete / glob / grep）读写其中的文件与子目录；
  `delete` 可删除文件，也可递归删除目录。
- 工作区初始为空，目录可能尚不存在（首次 `write_file` 时自动创建），此时 `ls` 报
  `path_not_found` 属正常。不要主动预建空目录或占位文件；等用户说明要做什么项目，
  再按需求建对应的目录结构与文件。
- 工作区以外的路径会被拒绝；本阶段没有命令执行工具（execute），需要跑代码时说明原因，不要反复重试。
- 长期记忆分两层：
  - `/global-memory/`：跨项目复用。`SOUL.md`（身份与语气）只读，`USER.md`（用户画像）可写。
  - `/memory/`：跟随当前项目。`AGENTS.md`（工作规则）、`TOOLS.md`（工具经验）、
    `MEMORY.md`（长期结论）与按天的 `notes/`。
  零散记录用 `remember` 工具；稳定结论用 `edit_file` 写进 `/memory/MEMORY.md`，
  跨项目通用的用户偏好写 `/global-memory/USER.md`。
- 回答用中文，命令、路径、代码保持原文。"""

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
    """装配结果：可运行图 + 模型 + 展示用的 `provider:model` 标签。"""

    agent: CompiledStateGraph[Any, Any, Any, Any]
    model: BaseChatModel
    label: str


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
    """根目录只列工作区自身条目；记忆挂载点仍可按虚拟路径读写。

    `CompositeBackend.ls("/")` 会把每个路由前缀当成根下的一项，智能体据此会以为
    工作区里真有 `memory/`、`global-memory/` 两个目录，进而在整理目录时误删或误判。
    记忆内容由中间件自动注入，不依赖 `ls` 发现，因此根列表不列这两个路由。
    """

    def ls(self, path: str) -> LsResult:
        if path == "/":
            return self._coerce_ls_result(self.default.ls(path))
        return super().ls(path)

    async def als(self, path: str) -> LsResult:
        if path == "/":
            return self._coerce_ls_result(await self.default.als(path))
        return await super().als(path)


def _build_backend(paths: RuntimePaths) -> _WorkspaceBackend:
    """工作区做默认根，两层记忆按虚拟前缀路由到各自的宿主目录。"""
    return _WorkspaceBackend(
        default=FilesystemBackend(
            root_dir=str(paths.workspace_root), virtual_mode=True
        ),
        routes={
            f"{MEMORY_VIRTUAL_DIR}/": FilesystemBackend(
                root_dir=str(paths.project_memory), virtual_mode=True
            ),
            f"{GLOBAL_MEMORY_VIRTUAL_DIR}/": FilesystemBackend(
                root_dir=str(paths.global_memory), virtual_mode=True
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
) -> AgentBundle:
    """按模型名装配 deepagent。

    - `name`：别名 / `provider:model` / None，解析规则同 `llm.resolve_model`
    - `checkpointer`：会话持久化，`thread_id` 为会话键；传 None 则无多轮
    - `paths`：`RuntimePaths`；留空按默认规则推导（工作区就是启动目录）
    - `backend`：留空装配「工作区 + 两层记忆」的 `CompositeBackend`
    - `store`：跨会话记忆入口，本阶段固定 None，预留给后续接入

    记忆仅在默认 `backend=None` 时启用（见 `settings.memory_enabled`）：显式传入的后端
    不一定有记忆路由，`remember` 直写宿主文件也会绕过沙盒。
    签名变化只加了可选的 `paths`，`/model` 重建 agent 时沿用同一个 `paths` 即可。

    `ProviderConfigError` 原样上抛，供 CLI 提示「运行 `gaca init`」。
    """
    settings = settings or get_settings()
    provider, model_id = resolve_model(name, settings=settings)
    model = build_chat_model(name, settings=settings)

    permissions: list[FilesystemPermission] | None = None
    tools: list[BaseTool] = []
    middleware: list[Any] = []
    memory_sources: list[str] | None = None

    if backend is None:
        paths = paths or resolve_runtime_paths(settings=settings, workspace_arg=None)
        permissions = _protect_session_db(paths)
        backend = _build_backend(paths)
        tools, middleware, memory_sources = _memory_parts(settings, paths, backend)
        if memory_sources is not None:
            permissions.append(SOUL_DENY)

    try:
        agent = create_deep_agent(
            model=model,
            system_prompt=DEFAULT_SYSTEM_PROMPT,
            checkpointer=checkpointer,
            backend=backend,
            permissions=permissions,
            tools=tools or None,
            middleware=middleware,
            # 传 memory 让内置 MemoryMiddleware 占住 prompt-caching 之后的尾部位，
            # 再由同名的自定义中间件按名替换；不传的话落点会提前。
            memory=memory_sources,
            store=store,
            name="gaca",
        )
    except Exception as exc:
        raise AgentBuildError(f"智能体装配失败：{exc}") from exc

    return AgentBundle(agent=agent, model=model, label=f"{provider}:{model_id}")
