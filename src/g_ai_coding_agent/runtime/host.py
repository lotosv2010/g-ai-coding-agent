"""host 执行器：直接在宿主机跑命令，工作目录就是工作区真实路径。

Windows 用 `shell=True`（即 `cmd.exe`），POSIX 用 `/bin/sh -c`。**绝不能用 `bash`**：
Windows 上 `C:\\Windows\\System32\\bash.exe` 会静默把命令转发进 WSL，Git Bash 的
`bash.exe` 又会把 `D:` 显示成 `/d/`——两者都会让「宿主机执行」名不副实。
"""

from __future__ import annotations

import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass

from .executor import ExecResult, run_capture

__all__ = ["HostExecutor"]


@dataclass(frozen=True, slots=True)
class HostExecutor:
    """在 `workdir` 内用系统默认 shell 执行命令。"""

    workdir: str
    name: str = "host"

    def run(
        self,
        command: str,
        *,
        timeout: int,
        on_output: Callable[[str], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> ExecResult:
        if sys.platform == "win32":
            return run_capture(
                command,
                cwd=self.workdir,
                timeout=timeout,
                shell=True,
                on_output=on_output,
                cancel_event=cancel_event,
            )
        return run_capture(
            ["/bin/sh", "-c", command],
            cwd=self.workdir,
            timeout=timeout,
            on_output=on_output,
            cancel_event=cancel_event,
        )
