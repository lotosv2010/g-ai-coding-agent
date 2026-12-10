"""终端单选菜单：方向键移动、回车确认，交互风格参考 Claude Code CLI。

不引入新依赖：Windows 用 `msvcrt` 逐键读取，POSIX 切 raw 模式读字节；
非交互终端（管道、CI）回退到编号输入，保证向导仍可用。
特殊符号（指针、勾选、方向箭头）按终端编码探测，编码不支持时退回 ASCII。
"""

from __future__ import annotations

import sys
from dataclasses import dataclass

from rich.cells import cell_len
from rich.console import Group, RenderableType
from rich.live import Live
from rich.text import Text

from .render import console

Key = str  # "up" | "down" | "enter" | "cancel"


def _can_encode(text: str) -> bool:
    encoding = getattr(sys.stdout, "encoding", None) or "ascii"
    try:
        text.encode(encoding)
    except (UnicodeEncodeError, LookupError):
        return False
    return True


#: GBK 等旧编码下退回 ASCII，避免写入控制台时报编码错误。
POINTER = "❯" if _can_encode("❯") else ">"
CHECK = "✔" if _can_encode("✔") else "*"
HINT = "↑/↓ 选择 · 回车确认 · Esc 取消" if _can_encode("↑↓·") else "Up/Down 选择, Enter 确认, Esc 取消"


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
    if not _interactive():
        return _select_numbered(title, choices, index)

    chosen: int | None = None
    with Live(
        _render(title, choices, index), console=console, auto_refresh=False, transient=True
    ) as live:
        while True:
            key = _read_key()
            if key == "enter":
                chosen = index
                break
            if key == "cancel":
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


def _interactive() -> bool:
    try:
        return sys.stdin.isatty() and console.is_terminal
    except (AttributeError, ValueError):
        return False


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


def _read_key() -> Key | None:
    return _read_key_windows() if sys.platform == "win32" else _read_key_posix()


def _read_key_windows() -> Key | None:
    import msvcrt

    char = msvcrt.getwch()
    if char in {"\x00", "\xe0"}:  # 方向键前缀，下一字节是功能码
        code = msvcrt.getwch()
        return {"H": "up", "P": "down"}.get(code)
    if char in {"\r", "\n"}:
        return "enter"
    if char in {"\x1b", "\x03"}:  # Esc / Ctrl+C
        return "cancel"
    return None


def _read_key_posix() -> Key | None:
    import select as select_module
    import termios
    import tty

    fd = sys.stdin.fileno()
    saved = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        char = sys.stdin.read(1)
        if char == "\x1b":
            # 单独 Esc 不会有后续字节；用短超时区分 Esc 与方向键序列。
            if not select_module.select([sys.stdin], [], [], 0.05)[0]:
                return "cancel"
            return {"[A": "up", "[B": "down"}.get(sys.stdin.read(2))
        if char in {"\r", "\n"}:
            return "enter"
        if char == "\x03":
            return "cancel"
        return None
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, saved)
