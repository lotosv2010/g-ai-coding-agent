"""智能体装配层：模型 + deepagents + 会话持久化。

本包是唯一允许 import `deepagents` 的包，导入点集中在三个模块：

- `assembly`：`build_agent()` 产出可运行图，`cli/` 通过这里使用智能体
- `memory`：两层长期记忆的布局、预算与中间件，`cli/` 只读这里的状态
- `sandbox`：命令执行的 deepagents 后端（`SandboxExecBackend`）与审批配置

另有 `sessions`（LangGraph checkpointer 与会话元数据表）与 `approval`
（把 HITL 中断解析成中立结构，`cli/` 审批 UI 只依赖它）。
"""

from __future__ import annotations

# 执行器状态经 `AgentBundle.sandbox` 传给 `cli/`；这里转出类型只为标注，`cli/` 不 import runtime。
from g_ai_coding_agent.runtime import ExecutorStatus, ResolvedExecutor

from .approval import (
    ApprovalRequest,
    decline_elicitations,
    pending_approvals,
    pending_elicitations,
    reject_all,
    resume_command,
)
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
    "ApprovalRequest",
    "CheckpointerHandle",
    "ExecutorStatus",
    "MemoryStatus",
    "ResolvedExecutor",
    "SessionMeta",
    "SessionStore",
    "build_agent",
    "decline_elicitations",
    "memory_status",
    "new_thread_id",
    "open_checkpointer",
    "pending_approvals",
    "pending_elicitations",
    "reject_all",
    "resolve_db_path",
    "resume_command",
]
