"""智能体装配：把模型、checkpointer 与 deepagents 装配成可运行图。

这是全仓库唯一 import `deepagents` 的地方，`cli/` 只依赖本模块。
规格见 `docs/specs/001-agent-core.md`、`006-session-memory.md` 与 `007-workspace-filesystem.md`。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from deepagents import FilesystemPermission, create_deep_agent
from deepagents.backends import FilesystemBackend
from deepagents.backends.protocol import BackendProtocol
from langchain_core.language_models import BaseChatModel
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph.state import CompiledStateGraph
from langgraph.store.base import BaseStore

from g_ai_coding_agent.config import Settings, get_settings
from g_ai_coding_agent.llm import build_chat_model, resolve_model

__all__ = ["DEFAULT_SYSTEM_PROMPT", "AgentBuildError", "AgentBundle", "build_agent"]

DEFAULT_SYSTEM_PROMPT = """你是一个本地运行的 AI 编程智能体。

- 工作区是宿主机上的 `workspace/` 目录，虚拟路径以 `/` 为根。用文件工具
  （ls / read_file / write_file / edit_file / delete / glob / grep）读写其中的文件与子目录；
  `delete` 可删除文件，也可递归删除目录。
- 读取、写入工作区以外的路径会被拒绝；本阶段没有命令执行工具（execute），需要跑代码时说明原因，不要反复重试。
- 回答用中文，命令、路径、代码保持原文。"""


class AgentBuildError(RuntimeError):
    """智能体装配失败（非配置类错误）。"""


@dataclass(frozen=True, slots=True)
class AgentBundle:
    """装配结果：可运行图 + 模型 + 展示用的 `provider:model` 标签。"""

    agent: CompiledStateGraph[Any, Any, Any, Any]
    model: BaseChatModel
    label: str


def _workspace_root(settings: Settings) -> Path:
    """解析工作区根目录并确保存在；相对路径按进程当前目录解析。"""
    root = settings.workspace_dir
    if not root.is_absolute():
        root = Path.cwd() / root
    root = root.resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def _protect_session_db(settings: Settings, root: Path) -> list[FilesystemPermission]:
    """会话库落在工作区内时禁止智能体读写，避免改坏自己的历史。

    只列精确文件名：deepagents 对首段含通配符的 deny 规则会保守判定为「可匹配任意位置」，
    进而拦掉所有目录删除（`/sessions.db*` 会让 `delete("/任何目录")` 失败）。
    """
    if str(settings.session_db).strip() in {":memory:", "memory:"}:
        return []
    db = settings.session_db
    if not db.is_absolute():
        db = Path.cwd() / db
    db = db.resolve()
    if not db.is_relative_to(root) or db == root:
        return []
    relative = db.relative_to(root).as_posix()
    paths = [f"/{relative}"]
    paths += [f"/{relative}{suffix}" for suffix in ("-wal", "-shm", "-journal")]
    return [
        FilesystemPermission(
            operations=["read", "write"],
            paths=paths,
            mode="deny",
        )
    ]


def build_agent(
    name: str | None = None,
    *,
    checkpointer: BaseCheckpointSaver | None,
    settings: Settings | None = None,
    backend: BackendProtocol | None = None,
    store: BaseStore | None = None,
) -> AgentBundle:
    """按模型名装配 deepagent。

    - `name`：别名 / `provider:model` / None，解析规则同 `llm.resolve_model`
    - `checkpointer`：会话持久化，`thread_id` 为会话键；传 None 则无多轮
    - `backend`：留空装配工作区 `FilesystemBackend`（限定 `Settings.workspace_dir`，默认 `workspace/`）
    - `store`：跨会话记忆入口，本阶段固定 None，预留给后续接入

    `ProviderConfigError` 原样上抛，供 CLI 提示「运行 `gaca init`」。
    """
    settings = settings or get_settings()
    provider, model_id = resolve_model(name, settings=settings)
    model = build_chat_model(name, settings=settings)

    permissions: list[FilesystemPermission] | None = None
    if backend is None:
        root = _workspace_root(settings)
        backend = FilesystemBackend(root_dir=str(root), virtual_mode=True)
        permissions = _protect_session_db(settings, root)

    try:
        agent = create_deep_agent(
            model=model,
            system_prompt=DEFAULT_SYSTEM_PROMPT,
            checkpointer=checkpointer,
            backend=backend,
            permissions=permissions,
            store=store,
            name="gaca",
        )
    except Exception as exc:
        raise AgentBuildError(f"智能体装配失败：{exc}") from exc

    return AgentBundle(agent=agent, model=model, label=f"{provider}:{model_id}")
