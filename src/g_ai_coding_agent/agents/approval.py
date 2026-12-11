"""审批中断的中立视图：把 LangGraph 的 HITL 中断转成结构化的 `ApprovalRequest`。

`cli/` 只依赖这里，不 import `langchain.agents.middleware` 与 `langgraph.types` 的内部类型。
拒绝也走 `Command(resume={"decisions": [...]})`：HITL 会把被拒的工具调用补成一条失败的
`ToolMessage`，历史因此保持合法，模型能看到拒绝原因。

MCP 服务端主动索要输入（`mcp_elicitation`）是另一类中断：它没有 `action_requests`，
恢复格式是 `Command(resume={"responses": {...}})`。当前版本不提供交互界面，统一自动拒绝。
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
    "decline_elicitations",
    "pending_approvals",
    "pending_elicitations",
    "reject_all",
    "resume_command",
]

#: 拒绝时回给模型的说明；它会被包成一条失败的 `ToolMessage`。
REJECT_MESSAGE = "用户拒绝执行该操作。不要重试同一个调用，除非用户明确要求。"

#: 用户中断审批（Ctrl+C / Esc）时的说明。
CANCEL_MESSAGE = "用户取消了本次审批，操作未执行。"

#: `langchain.mcp.elicitation` 的中断类型；硬编码避免 import 触发 Beta 警告。
_ELICITATION_TYPE = "mcp_elicitation"

#: 中断里最像「操作对象」的字段：`execute` 是 `command`，浏览器工具是 url / 元素或文本。
_DETAIL_KEYS = ("command", "url", "element", "ref", "text", "selector", "path")


@dataclass(frozen=True, slots=True)
class ApprovalRequest:
    """一条待审批的工具调用：`execute` 命令或需要确认的其他工具（如浏览器操作）。"""

    tool: str
    command: str
    reason: str


def _field(obj: Any, name: str) -> Any:
    """兼容 dict 与对象两种形状（HITL 的 payload 在版本间可能是 TypedDict 或模型）。"""
    if isinstance(obj, dict):
        return obj.get(name)
    return getattr(obj, name, None)


def _detail(args: Any) -> str:
    """从工具入参里挑一个最像「操作对象」的值，用于提示行；没有就返回空串。"""
    if not isinstance(args, dict):
        return ""
    for key in _DETAIL_KEYS:
        value = args.get(key)
        if isinstance(value, str) and value:
            return value
    return ""


def _payload(interrupt: Any) -> Any:
    value = _field(interrupt, "value")
    return interrupt if value is None else value


def pending_approvals(interrupts: Sequence[Any] | None) -> list[ApprovalRequest]:
    """摊平 `state.interrupts` 里的全部待审批调用，顺序与模型发出的顺序一致。"""
    requests: list[ApprovalRequest] = []
    for interrupt in interrupts or ():
        for action in _field(_payload(interrupt), "action_requests") or ():
            requests.append(
                ApprovalRequest(
                    tool=str(_field(action, "name") or "execute"),
                    command=_detail(_field(action, "args")),
                    reason=str(_field(action, "description") or ""),
                )
            )
    return requests


def pending_elicitations(interrupts: Sequence[Any] | None) -> list[str]:
    """列出正在索要输入的 MCP 工具名；没有 `mcp_elicitation` 就返回空表。"""
    tools: list[str] = []
    for interrupt in interrupts or ():
        payload = _payload(interrupt)
        if _field(payload, "type") != _ELICITATION_TYPE:
            continue
        tools.append(str(_field(payload, "tool_name") or "MCP 工具"))
    return tools


def decline_elicitations(interrupts: Sequence[Any] | None) -> Command:
    """拒绝所有待答的 MCP 索要输入，每个请求 key 都必须给一条回应。

    `langchain.mcp.elicitation` 的 `_build_responses` 要求 responses 覆盖全部 request key，
    缺任何一个都会抛 `ValueError`，所以按中断里的 `requests` 逐个补 `decline`。
    """
    responses: dict[str, dict[str, str]] = {}
    for interrupt in interrupts or ():
        payload = _payload(interrupt)
        if _field(payload, "type") != _ELICITATION_TYPE:
            continue
        for request in _field(payload, "requests") or ():
            key = _field(request, "key")
            if key:
                responses[str(key)] = {"action": "decline"}
    return Command(resume={"responses": responses})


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
