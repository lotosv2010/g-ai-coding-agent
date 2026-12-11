"""终端单选菜单：方向键移动、回车确认，交互风格参考 Claude Code CLI。

逐键读取与编码探测复用 `cli/terminal.py`；非交互终端（管道、CI）回退到编号输入，
保证向导仍可用。特殊符号（指针、勾选、方向箭头）按终端编码探测，编码不支持时退回 ASCII。
"""

from __future__ import annotations

from dataclasses import dataclass

from rich.cells import cell_len
from rich.console import Group, RenderableType
from rich.live import Live
from rich.text import Text

from .render import console
from .terminal import can_encode, is_interactive, raw_mode, read_key

#: GBK 等旧编码下退回 ASCII，避免写入控制台时报编码错误。
POINTER = "❯" if can_encode("❯") else ">"
CHECK = "✔" if can_encode("✔") else "*"
HINT = "↑/↓ 选择 · 回车确认 · Esc 取消" if can_encode("↑↓·") else "Up/Down 选择, Enter 确认, Esc 取消"


@dataclass(frozen=True)
class Choice:
    """菜单项：`label` 为选中后返回的文本，`description` 为右侧灰色的补充说明。"""

    label: str
    description: str = ""


def move(index: int, step: int, size: int) -> int:
    """在 0..size-1 内循环移动；空菜单返回 0。"""
    if size <= 0:
        return 0
    return (index + step) % size


def select(title: str, choices: list[Choice], *, default: int = 0) -> int | None:
    """显示单选菜单，返回选中下标；Esc / Ctrl+C 返回 None。"""
    if not choices:
        raise ValueError("choices 不能为空")
    index = min(max(default, 0), len(choices) - 1)
    if not is_interactive():
        return _select_numbered(title, choices, index)

    chosen: int | None = None
    with Live(
        _render(title, choices, index), console=console, auto_refresh=False, transient=True
    ) as live, raw_mode():
        while True:
            key = read_key()
            if key == "enter":
                chosen = index
                break
            # `read_key` 只是被 Ctrl+C 拦下来时返回 cancel；单独的 Esc 返回 esc。
            if key in {"cancel", "esc"}:
                break
            if key == "up":
                index = move(index, -1, len(choices))
            elif key == "down":
                index = move(index, 1, len(choices))
            else:
                continue
            live.update(_render(title, choices, index), refresh=True)

    if chosen is None:
        console.print("[dim]已取消[/]")
        return None
    console.print(
        Text.assemble((f"{CHECK} ", "green"), (title, ""), ("  ", ""), (choices[chosen].label, "bold"))
    )
    return chosen


def _render(title: str, choices: list[Choice], index: int) -> RenderableType:
    width = max(cell_len(choice.label) for choice in choices)
    lines: list[Text] = [Text(title, style="bold")]
    for position, choice in enumerate(choices):
        line = Text()
        if position == index:
            line.append(f"{POINTER} ", style="cyan bold")
            line.append(choice.label, style="cyan bold")
        else:
            line.append("  ")
            line.append(choice.label)
        if choice.description:
            line.append(" " * (width - cell_len(choice.label) + 2))
            line.append(choice.description, style="dim")
        lines.append(line)
    lines.append(Text(HINT, style="dim"))
    return Group(*lines)


def _select_numbered(title: str, choices: list[Choice], default: int) -> int | None:
    """非交互终端回退：打印编号列表，读一行序号。"""
    console.print(f"[bold]{title}[/]")
    for number, choice in enumerate(choices, start=1):
        suffix = f"  [dim]{choice.description}[/]" if choice.description else ""
        console.print(f"  {number}. {choice.label}{suffix}")
    while True:
        try:
            answer = console.input(f"选择 1-{len(choices)} [{default + 1}]: ").strip()
        except (EOFError, KeyboardInterrupt):
            return None
        if not answer:
            return default
        try:
            number = int(answer)
        except ValueError:
            continue
        if 1 <= number <= len(choices):
            return number - 1
