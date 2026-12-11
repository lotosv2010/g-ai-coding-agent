"""工具审批 UI：把挂起的可疑调用逐条交给用户确认。

只依赖 `agents.approval` 的中立结构，不碰 LangGraph 的 HITL 内部类型。
拒绝也走 `Command(resume=...)`：HITL 会把被拒的调用补成失败的 `ToolMessage`，
历史保持合法，模型能看到拒绝原因。目前主要是 `execute`，浏览器工具也可能走到这里。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from rich.text import Text

from g_ai_coding_agent.agents import ApprovalRequest, resume_command

from .render import console, print_info
from .select import Choice, select

__all__ = ["review"]

_APPROVE = "批准"
_REJECT = "拒绝"


def _summary(request: ApprovalRequest) -> str:
    """提示行：优先用中断自带的说明，否则用「工具名：操作对象」。"""
    if request.reason:
        return request.reason
    if request.command:
        return f"{request.tool}：{request.command}"
    return request.tool


def review(requests: Sequence[ApprovalRequest]) -> Any:
    """逐条选择批准或拒绝；Esc / Ctrl+C 视为整批拒绝，操作不执行。"""
    approved: list[bool] = []
    for request in requests:
        console.print()
        console.print(Text.assemble(("▲ ", "bold yellow"), (_summary(request), "yellow")))
        index = select(
            "是否执行该操作？",
            [
                Choice(_APPROVE, "按上面的操作执行"),
                Choice(_REJECT, "不执行，并把原因告诉模型"),
            ],
            # 只有可疑操作才会走到这里，默认停在“拒绝”上。
            default=1,
        )
        if index is None:
            approved.extend([False] * (len(requests) - len(approved)))
            print_info("已取消审批，剩余操作不再执行。")
            break
        approved.append(index == 0)
    return resume_command(approved)
