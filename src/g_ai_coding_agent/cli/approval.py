"""命令审批 UI：把挂起的 `execute` 调用逐条交给用户确认。

只依赖 `agents.approval` 的中立结构，不碰 LangGraph 的 HITL 内部类型。
拒绝也走 `Command(resume=...)`：HITL 会把被拒的调用补成失败的 `ToolMessage`，
历史保持合法，模型能看到拒绝原因。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from rich.text import Text

from g_ai_coding_agent.agents import ApprovalRequest, resume_command

from .render import console, print_info
from .select import Choice, select

__all__ = ["review"]

_APPROVE = "批准执行"
_REJECT = "拒绝执行"


def review(requests: Sequence[ApprovalRequest]) -> Any:
    """逐条选择批准或拒绝；Esc / Ctrl+C 视为整批拒绝，命令不执行。"""
    approved: list[bool] = []
    for request in requests:
        console.print()
        console.print(
            Text.assemble(
                ("▲ ", "bold yellow"),
                (request.reason or f"命令：{request.command}", "yellow"),
            )
        )
        index = select(
            "是否执行该命令？",
            [
                Choice(_APPROVE, "按上面的命令执行"),
                Choice(_REJECT, "不执行，并把原因告诉模型"),
            ],
            # 只有可疑命令才会走到这里，默认停在“拒绝”上。
            default=1,
        )
        if index is None:
            approved.extend([False] * (len(requests) - len(approved)))
            print_info("已取消审批，剩余命令不再执行。")
            break
        approved.append(index == 0)
    return resume_command(approved)
