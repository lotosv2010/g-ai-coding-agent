"""审批中断的中立视图：把 LangGraph 的 HITL 中断转成结构化的 `ApprovalRequest`。

`cli/` 只依赖这里，不 import `langchain.agents.middleware` 与 `langgraph.types` 的内部类型。
拒绝也走 `Command(resume={"decisions": [...]})`：HITL 会把被拒的工具调用补成一条失败的
`ToolMessage`，历史因此保持合法，模型能看到拒绝原因。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from langgraph.types import Command

__all__ = [
    "CANCEL_MESSAGE",
    "REJECT_MESSAGE",
    "ApprovalRequest",
    "pending_approvals",
    "resume_command",
]

#: 拒绝时回给模型的说明；它会被包成一条失败的 `ToolMessage`。
REJECT_MESSAGE = "用户拒绝执行该命令。不要重试同一条命令，除非用户明确要求。"

#: 用户中断审批（Ctrl+C / Esc）时的说明。
CANCEL_MESSAGE = "用户取消了本次审批，命令未执行。"


@dataclass(frozen=True, slots=True)
class ApprovalRequest:
    """一条待审批的工具调用；当前只有 `execute` 会走到这里。"""

    tool: str
    command: str
    reason: str


def _field(obj: Any, name: str) -> Any:
    """兼容 dict 与对象两种形状（HITL 的 payload 在版本间可能是 TypedDict 或模型）。"""
    if isinstance(obj, dict):
        return obj.get(name)
    return getattr(obj, name, None)


def pending_approvals(interrupts: Sequence[Any] | None) -> list[ApprovalRequest]:
    """摊平 `state.interrupts` 里的全部待审批调用，顺序与模型发出的顺序一致。"""
    requests: list[ApprovalRequest] = []
    for interrupt in interrupts or ():
        value = _field(interrupt, "value")
        if value is None:
            value = interrupt
        for action in _field(value, "action_requests") or ():
            args = _field(action, "args") or {}
            command = str(args.get("command", "")) if isinstance(args, dict) else ""
            requests.append(
                ApprovalRequest(
                    tool=str(_field(action, "name") or "execute"),
                    command=command,
                    reason=str(_field(action, "description") or ""),
                )
            )
    return requests


def resume_command(approved: Sequence[bool]) -> Command:
    """按逐条批准结果构造恢复指令；`False` 转成 reject 并附原因。"""
    decisions: list[dict[str, str]] = []
    for ok in approved:
        if ok:
            decisions.append({"type": "approve"})
        else:
            decisions.append({"type": "reject", "message": REJECT_MESSAGE})
    return Command(resume={"decisions": decisions})


def reject_all(requests: Sequence[Any], *, message: str = CANCEL_MESSAGE) -> Command:
    """整批拒绝（用户取消审批时用），保持决定数与待审调用数一致。"""
    count = max(len(pending_approvals(requests)), 1)
    decisions = [{"type": "reject", "message": message} for _ in range(count)]
    return Command(resume={"decisions": decisions})
