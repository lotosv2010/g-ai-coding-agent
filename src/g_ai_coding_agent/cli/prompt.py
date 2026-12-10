"""交互式输入行：输入 `/` 时在下方实时列出匹配的斜杠命令。

不引入新依赖：Windows 用 `msvcrt` 逐键读取，POSIX 切 raw 模式按字节读取
（UTF-8 多字节字符按字节数补齐后整体解码）；非交互终端回退到普通 `input`。
"""

from __future__ import annotations

import os
import sys
from collections.abc import Iterator, Sequence
from contextlib import contextmanager

from rich.cells import cell_len
from rich.console import Group, RenderableType
from rich.live import Live
from rich.text import Text

from .commands import CommandSpec
from .render import console
from .select import POINTER, _can_encode

#: 提示符；不可编码控制台由 Rich 的 markup 仍然渲染成 ASCII `>`。
PROMPT = "[bold cyan]> [/]"
_PROMPT_STYLE = "bold cyan"

#: 建议列表底部的一行快捷键说明。
HINT = (
    "↑/↓ 选择 · Tab 补全 · Enter 确认"
    if _can_encode("↑↓·")
    else "Up/Down 选择, Tab 补全, Enter 确认"
)

#: 方向键的按键名。
_ARROWS = {"up", "down", "left", "right", "home", "end"}


def read_line(commands: Sequence[CommandSpec]) -> str:
    """读一行输入。

    交互终端下接管按键：行首为 `/` 且尚未输入空格时，在输入行下方列出匹配命令，
    ↑/↓ 移动高亮、Tab 补全、Enter 采用当前高亮项。非交互终端回退到普通 `input`。
    """
    if not _interactive():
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
        with _raw_mode(), Live(
            console=console, auto_refresh=False, transient=True
        ) as live:
            while True:
                matches = [] if suppress else _matches(buffer, commands)
                if not matches:
                    index = -1
                elif index < 0 or index >= len(matches):
                    index = 0
                live.update(_render(buffer, pos, matches, index), refresh=True)

                key = _read_key()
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


def _interactive() -> bool:
    try:
        return sys.stdin.isatty() and console.is_terminal
    except (AttributeError, ValueError):
        return False


@contextmanager
def _raw_mode() -> Iterator[None]:
    """POSIX 切 raw 模式；Windows 逐键读取不需要预处理。"""
    if sys.platform == "win32":
        yield
        return
    import termios
    import tty

    fd = sys.stdin.fileno()
    saved = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        yield
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, saved)


def _read_key() -> str | None:
    return _read_key_windows() if sys.platform == "win32" else _read_key_posix()


def _read_key_windows() -> str | None:
    import msvcrt

    char = msvcrt.getwch()
    if char in {"\x00", "\xe0"}:  # 功能键前缀，下一字节是键码
        code = msvcrt.getwch()
        return {
            "H": "up",
            "P": "down",
            "K": "left",
            "M": "right",
            "G": "home",
            "O": "end",
        }.get(code)
    if char == "\r":
        return "enter"
    if char in {"\x08", "\x7f"}:
        return "backspace"
    if char == "\t":
        return "tab"
    if char == "\x03":
        return "cancel"
    if char == "\x04":
        return "eof"
    if char == "\x1b":
        return "esc"
    return char


def _read_key_posix() -> str | None:
    import select as select_module

    fd = sys.stdin.fileno()
    char = os.read(fd, 1)
    if not char:
        return "eof"
    byte = char[0]

    if byte == 0x1B:  # Esc 或方向键序列
        if not select_module.select([fd], [], [], 0.05)[0]:
            return "esc"
        if os.read(fd, 1) != b"[":
            return None
        return {
            b"A": "up",
            b"B": "down",
            b"C": "right",
            b"D": "left",
            b"H": "home",
            b"F": "end",
        }.get(os.read(fd, 1))
    if byte in {0x0D, 0x0A}:
        return "enter"
    if byte in {0x08, 0x7F}:
        return "backspace"
    if byte == 0x09:
        return "tab"
    if byte == 0x03:
        return "cancel"
    if byte == 0x04:
        return "eof"
    if byte < 0x80:
        return chr(byte)

    # UTF-8 前导字节：110xxxxx 两字节、1110xxxx 三字节、其余四字节。
    extra = 1 if byte >> 5 == 0b110 else 2 if byte >> 4 == 0b1110 else 3
    rest = os.read(fd, extra)
    try:
        return (char + rest).decode("utf-8")
    except UnicodeDecodeError:
        return None
