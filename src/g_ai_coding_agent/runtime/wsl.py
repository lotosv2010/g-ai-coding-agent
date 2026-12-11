"""WSL 执行器：把宿主机工作区映射成 `/mnt/<盘符>/...`，用 `wsl.exe` 在 Linux 内执行。

命令体走 base64 传输：`echo <b64> | base64 -d | bash`，避免 Windows 与 Linux 之间的
引号、换行与编码差异（GBK 控制台下直接传中文会乱码）。
"""

from __future__ import annotations

import base64
import shlex
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .executor import ExecResult, run_capture

__all__ = ["WslExecutor", "map_workspace", "win_to_wsl_path"]


def win_to_wsl_path(path: str | Path) -> str:
    """按固定规则把 `D:\\a\\b` 映射成 `/mnt/d/a/b`；UNC 路径抛 `ValueError`。

    纯函数，不调 `wsl.exe`。映射失败（UNC、非盘符路径）时由 `map_workspace()` 回退到
    `wslpath -a`。
    """
    raw = str(path)
    if raw.startswith(("\\\\", "//")):
        raise ValueError(f"UNC 路径无法按盘符映射：{raw}")
    drive, rest = _split_drive(raw)
    if not drive:
        raise ValueError(f"不是盘符路径：{raw}")
    return f"/mnt/{drive.lower()}{rest.replace(chr(92), '/')}"


def _split_drive(raw: str) -> tuple[str, str]:
    """`D:\\a\\b` → (`d`, `\\a\\b`)；取不到盘符返回空串。"""
    stripped = raw.strip()
    if len(stripped) >= 2 and stripped[1] == ":" and stripped[0].isalpha():
        return stripped[0].lower(), stripped[2:]
    return "", stripped


def map_workspace(path: str | Path, *, distro: str | None = None) -> str:
    """规则映射优先，失败时回退 `wsl.exe -e wslpath -a`（例如 `--workspace` 给了 UNC 路径）。"""
    try:
        return win_to_wsl_path(path)
    except ValueError:
        pass

    args = ["wsl.exe"]
    if distro:
        args += ["-d", distro]
    args += ["-e", "wslpath", "-a", str(path)]
    probe = run_capture(args, timeout=15)
    mapped = probe.output.strip()
    if probe.exit_code != 0 or not mapped.startswith("/"):
        detail = probe.output or f"exit {probe.exit_code}"
        raise ValueError(f"wslpath 映射失败：{detail}")
    return mapped


@dataclass(frozen=True, slots=True)
class WslExecutor:
    """在 WSL 发行版的 `workdir`（`/mnt/...`）内执行命令。"""

    workdir: str
    distro: str | None = None
    name: str = "wsl"

    def run(
        self,
        command: str,
        *,
        timeout: int,
        on_output: Callable[[str], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> ExecResult:
        body = f"cd {shlex.quote(self.workdir)} && {command}"
        encoded = base64.b64encode(body.encode("utf-8")).decode("ascii")
        script = f"echo {encoded} | base64 -d | bash"
        args = ["wsl.exe"]
        if self.distro:
            args += ["-d", self.distro]
        args += ["-e", "bash", "-c", script]
        return run_capture(args, timeout=timeout, on_output=on_output, cancel_event=cancel_event)
