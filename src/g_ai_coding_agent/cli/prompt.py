"""交互式输入行：输入 `/` 时在下方实时列出匹配的斜杠命令。

逐键读取、raw 模式与编码探测复用 `cli/terminal.py`；非交互终端回退到普通 `input`。
"""

from __future__ import annotations

from collections.abc import Sequence

from rich.cells import cell_len
from rich.console import Group, RenderableType
from rich.live import Live
from rich.text import Text

from .commands import CommandSpec
from .render import console
from .select import POINTER
from .terminal import can_encode, is_interactive, raw_mode, read_key

#: 提示符；不可编码控制台由 Rich 的 markup 仍然渲染成 ASCII `>`。
PROMPT = "[bold cyan]> [/]"
_PROMPT_STYLE = "bold cyan"

#: 建议列表底部的一行快捷键说明。
HINT = (
    "↑/↓ 选择 · Tab 补全 · Enter 确认"
    if can_encode("↑↓·")
    else "Up/Down 选择, Tab 补全, Enter 确认"
)

#: 方向键的按键名。
_ARROWS = {"up", "down", "left", "right", "home", "end"}


def read_line(commands: Sequence[CommandSpec]) -> str:
    """读一行输入。

    交互终端下接管按键：行首为 `/` 且尚未输入空格时，在输入行下方列出匹配命令，
    ↑/↓ 移动高亮、Tab 补全、Enter 采用当前高亮项。非交互终端回退到普通 `input`。
    """
    if not is_interactive():
        return console.input(PROMPT)
    try:
        return _read_interactive(commands)
    except (KeyboardInterrupt, EOFError):
        raise
    except (ImportError, OSError):
        # 控制台 API 不可用（如非原生终端）：退回行缓冲输入。
        return console.input(PROMPT)


def _read_interactive(commands: Sequence[CommandSpec]) -> str:
    buffer = ""
    pos = 0
    index = -1
    # Esc 收起建议后，直到下一次编辑前都不再弹出。
    suppress = False

    # 光标块由自己绘制；隐藏原生光标，避免它停在建议列表底部。
    console.show_cursor(False)
    try:
        with raw_mode(), Live(
            console=console, auto_refresh=False, transient=True
        ) as live:
            while True:
                matches = [] if suppress else _matches(buffer, commands)
                if not matches:
                    index = -1
                elif index < 0 or index >= len(matches):
                    index = 0
                live.update(_render(buffer, pos, matches, index), refresh=True)

                key = read_key()
                if key is None:
                    continue

                if key == "enter":
                    if matches and index >= 0:
                        buffer = matches[index].name
                    break
                if key == "cancel":  # Ctrl+C
                    raise KeyboardInterrupt
                if key == "eof":  # Ctrl+D
                    if not buffer:
                        raise EOFError
                    continue
                if key == "esc":
                    suppress = bool(matches)
                    continue
                if key == "tab":
                    if matches and index >= 0:
                        buffer = matches[index].name
                        pos = len(buffer)
                        suppress = True
                    continue
                if key == "up":
                    if matches:
                        index = (index - 1) % len(matches)
                    continue
                if key == "down":
                    if matches:
                        index = (index + 1) % len(matches)
                    continue
                if key in _ARROWS:
                    pos = _move_cursor(key, pos, len(buffer))
                    continue
                if key == "backspace":
                    if pos > 0:
                        buffer = buffer[: pos - 1] + buffer[pos:]
                        pos -= 1
                        suppress = False
                    continue
                if not key.isprintable():
                    continue
                buffer = buffer[:pos] + key + buffer[pos:]
                pos += len(key)
                suppress = False
    finally:
        console.show_cursor(True)

    console.print(Text.assemble(("> ", _PROMPT_STYLE), (buffer,)))
    return buffer


def _move_cursor(key: str, pos: int, size: int) -> int:
    if key == "left":
        return max(0, pos - 1)
    if key == "right":
        return min(size, pos + 1)
    if key == "home":
        return 0
    return size


def _matches(buffer: str, commands: Sequence[CommandSpec]) -> list[CommandSpec]:
    """行首 `/` 且未输入空格时按命令名前缀匹配；`/` 单独输入匹配全部。"""
    if not buffer.startswith("/") or " " in buffer:
        return []
    prefix = buffer[1:].lower()
    return [spec for spec in commands if spec.name[1:].lower().startswith(prefix)]


def _render(
    buffer: str,
    pos: int,
    matches: Sequence[CommandSpec],
    index: int,
) -> RenderableType:
    """输入行 + 光标块；有匹配时在其下方追加建议列表。"""
    line = Text()
    line.append("> ", style=_PROMPT_STYLE)
    line.append(buffer[:pos])
    under = buffer[pos] if pos < len(buffer) else " "
    line.append(under, style="reverse")
    line.append(buffer[pos + 1 :])
    if not matches:
        return line

    width = max(cell_len(spec.usage) for spec in matches)
    rows: list[Text] = [line]
    for position, spec in enumerate(matches):
        row = Text()
        if position == index:
            row.append(f"{POINTER} ", style="cyan bold")
            row.append(spec.usage, style="cyan bold")
        else:
            row.append("  ")
            row.append(spec.usage)
        row.append(" " * (width - cell_len(spec.usage) + 2))
        row.append(spec.summary, style="dim")
        rows.append(row)
    rows.append(Text(HINT, style="dim"))
    return Group(*rows)
