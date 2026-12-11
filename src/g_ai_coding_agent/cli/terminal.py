"""终端底层能力：编码探测与逐键读取，供 `select` / `prompt` / `render` 共用。

Windows 用 `msvcrt` 逐键读取，不需要预处理；POSIX 必须切 raw 模式后按字节读取，
否则终端仍是行缓冲，方向键、Esc 与 Tab 都拿不到即时响应（见 `raw_mode`）。
只依赖标准库与 Rich；对 `render.console` 的引用放在函数内延迟导入，避免循环依赖。
"""

from __future__ import annotations

import os
import sys
from collections.abc import Iterator
from contextlib import contextmanager

__all__ = ["can_encode", "is_interactive", "raw_mode", "read_key"]


def _console_encoding() -> str:
    """Rich Console 实际写入流所用的编码；取不到时回退 stdout，再回退 ascii。"""
    try:
        from .render import console

        return console.encoding or "utf-8"
    except Exception:  # noqa: BLE001 - 探测失败只需回退
        return getattr(sys.stdout, "encoding", None) or "ascii"


def can_encode(text: str) -> bool:
    """当前控制台编码能否写入 `text`。

    旧版 Windows 控制台按 GBK 输出，`❯ ✔ ↑` 这类字符会抛 `UnicodeEncodeError`；
    调用方据此退回 ASCII 版本。
    """
    try:
        text.encode(_console_encoding())
    except (UnicodeEncodeError, LookupError):
        return False
    return True


def is_interactive() -> bool:
    """stdin 是终端且输出走终端（非管道、非 CI）。"""
    try:
        from .render import console

        return sys.stdin.isatty() and console.is_terminal
    except (AttributeError, ValueError):
        return False


@contextmanager
def raw_mode() -> Iterator[None]:
    """POSIX 切 raw 模式；Windows 逐键读取不需要预处理。

    `read_key()` 假定调用方已经进入 raw 模式（POSIX 分支直接 `os.read`），
    所有按键读取循环都必须用本上下文包住。
    """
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


def read_key() -> str | None:
    """读一个按键，返回键名或可打印字符；无法识别的键返回 None。

    键名：up / down / left / right / home / end / enter / backspace / tab /
    cancel（Ctrl+C）/ eof（Ctrl+D）/ esc。
    """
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
