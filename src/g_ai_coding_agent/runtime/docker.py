"""docker 执行器：把宿主机工作区 bind mount 到容器 `/workspace`，用一次性容器执行。

每次都是 `docker run --rm`：有一两秒启动开销，也不保留容器内全局状态；但工作区是
bind mount，`node_modules` 等产物仍落在宿主机，不受容器生命周期影响。

用 `-u <uid>:<gid>` 以宿主机用户身份运行，避免 Linux 上容器默认 root 留下宿主用户
无权删除的文件。Windows 上拿不到 uid，交给 Docker Desktop 的默认用户。
"""

from __future__ import annotations

import os
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass, field

from g_ai_coding_agent.config.defaults import DOCKER_IMAGE

from .executor import ExecResult, run_capture

__all__ = ["DockerExecutor"]

#: 容器内工作目录；与 `docker run -w` 保持一致。
CONTAINER_WORKDIR = "/workspace"


def _host_user() -> str | None:
    if sys.platform == "win32":
        return None
    getuid = getattr(os, "getuid", None)
    getgid = getattr(os, "getgid", None)
    if getuid is None or getgid is None:
        return None
    return f"{getuid()}:{getgid()}"


@dataclass(frozen=True, slots=True)
class DockerExecutor:
    """在 `image` 容器内、以宿主工作区为工作目录执行命令。"""

    host_workdir: str
    image: str = DOCKER_IMAGE
    workdir: str = field(default=CONTAINER_WORKDIR)
    name: str = "docker"

    def run(
        self,
        command: str,
        *,
        timeout: int,
        on_output: Callable[[str], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> ExecResult:
        args = ["docker", "run", "--rm", "-i"]
        user = _host_user()
        if user:
            args += ["-u", user]
        args += [
            "-v",
            f"{self.host_workdir}:{CONTAINER_WORKDIR}",
            "-w",
            CONTAINER_WORKDIR,
            self.image,
            "sh",
            "-c",
            command,
        ]
        return run_capture(args, timeout=timeout, on_output=on_output, cancel_event=cancel_event)
