"""智能体装配层：模型 + deepagents + 会话持久化。

- `assembly`：`build_agent()` 产出可运行图，`cli/` 通过这里使用智能体
- `sessions`：LangGraph checkpointer 与会话元数据表
- `memory`：两层长期记忆的布局、预算与中间件，`cli/` 只读这里的状态
"""

from __future__ import annotations

from .assembly import DEFAULT_SYSTEM_PROMPT, AgentBuildError, AgentBundle, build_agent
from .memory import MemoryStatus, memory_status
from .sessions import (
    CheckpointerHandle,
    SessionMeta,
    SessionStore,
    new_thread_id,
    open_checkpointer,
    resolve_db_path,
)

__all__ = [
    "DEFAULT_SYSTEM_PROMPT",
    "AgentBuildError",
    "AgentBundle",
    "CheckpointerHandle",
    "MemoryStatus",
    "SessionMeta",
    "SessionStore",
    "build_agent",
    "memory_status",
    "new_thread_id",
    "open_checkpointer",
    "resolve_db_path",
]
