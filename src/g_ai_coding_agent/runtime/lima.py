"""lima 执行器：通过 `limactl shell <instance>` 在实例内执行命令。

**首期是弱支持**：实例内的文件系统与宿主机工作区不同步，命令产物不会出现在
`workspace/` 下。只保证「在实例内的 `workdir` 下能跑命令」，状态详情里会明确提示，
见 `docs/specs/002-sandbox-lima.md` 与 `010-command-execution.md`。

命令体走 base64，理由同 `wsl.py`：避免引号、换行与编码差异。
"""

from __future__ import annotations

import base64
import shlex
import threading
from collections.abc import Callable
from dataclasses import dataclass

from g_ai_coding_agent.config.defaults import LIMA_INSTANCE
from g_ai_coding_agent.config.defaults import LIMA_WORKDIR as DEFAULT_WORKDIR

from .executor import ExecResult, run_capture

__all__ = ["DEFAULT_WORKDIR", "LimaExecutor"]


@dataclass(frozen=True, slots=True)
class LimaExecutor:
    """在 lima 实例的 `workdir` 内执行命令。"""

    workdir: str = DEFAULT_WORKDIR
    instance: str = LIMA_INSTANCE
    name: str = "lima"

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
        args = ["limactl", "shell", self.instance, "--", "bash", "-c", script]
        return run_capture(args, timeout=timeout, on_output=on_output, cancel_event=cancel_event)
