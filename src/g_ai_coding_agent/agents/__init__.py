"""智能体装配层：模型 + deepagents + 会话持久化。

本包是唯一允许 import `deepagents` 的包，导入点集中在三个模块：

- `assembly`：`build_agent()` 产出可运行图，`cli/` 通过这里使用智能体
- `memory`：两层长期记忆的布局、预算与中间件，`cli/` 只读这里的状态
- `skills`：三个技能来源的接入与只读清单，`/skills` 用
- `subagents`：三层子 Agent 定义的加载与只读清单，`/agents` 用
- `exec_backend`：命令执行的 deepagents 后端（`CommandExecBackend`）与审批配置

另有 `sessions`（LangGraph checkpointer 与会话元数据表）与 `approval`
（把 HITL 中断解析成中立结构，`cli/` 审批 UI 只依赖它）。
"""

from __future__ import annotations

# 执行器状态经 `AgentBundle.exec_status` 传给 `cli/`；这里转出类型只为标注，`cli/` 不 import runtime。
from g_ai_coding_agent.runtime import ExecutorStatus, ResolvedExecutor

from .approval import (
    DETAIL_KEYS,
    ApprovalRequest,
    decline_elicitations,
    pending_approvals,
    pending_elicitations,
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
)
from .skills import SkillEntry, skill_catalog
from .subagents import SubAgentEntry, load_subagent_specs

__all__ = [
    "DEFAULT_SYSTEM_PROMPT",
    "DETAIL_KEYS",
    "AgentBuildError",
    "AgentBundle",
    "ApprovalRequest",
    "CheckpointerHandle",
    "ExecutorStatus",
    "MemoryStatus",
    "ResolvedExecutor",
    "SessionMeta",
    "SessionStore",
    "SkillEntry",
    "SubAgentEntry",
    "build_agent",
    "decline_elicitations",
    "load_subagent_specs",
    "memory_status",
    "new_thread_id",
    "open_checkpointer",
    "pending_approvals",
    "pending_elicitations",
    "resume_command",
    "skill_catalog",
]
