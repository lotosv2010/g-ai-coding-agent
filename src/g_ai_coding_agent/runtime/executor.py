"""命令执行器：把「在工作区里跑一条 shell 命令」抽象成可插拔的实现。

四种环境（`host` / `wsl` / `docker` / `lima`）只共享这一个接口，
`agents/sandbox.py` 的 `SandboxExecBackend` 只认 `Executor`，不关心具体跑在哪。
自动探测与容错都在 `resolve_executor()`：环境缺失时返回 `executor=None` 并把原因写进
`status.detail`，启动不因缺依赖中断。

本包只依赖 `config`，**不 import `deepagents`**。规格见 `docs/specs/010-command-execution.md`。
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

__all__ = [
    "CREATE_NO_WINDOW",
    "ExecResult",
    "Executor",
    "ExecutorError",
    "ExecutorStatus",
    "ResolvedExecutor",
    "decode_output",
    "resolve_executor",
    "run_capture",
]


#: Windows 下隐藏子进程控制台窗口；POSIX 上不存在，取 0 不影响调用。
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
#: Windows 下让子进程成为新进程组组长，`taskkill /T` 才能连带后代一起结束。
CREATE_NEW_PROCESS_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)


@dataclass(frozen=True, slots=True)
class ExecResult:
    """一次命令执行的原始结果；截断由上层（沙盒后端）决定。"""

    output: str
    exit_code: int
    truncated: bool = False
    #: 是否由 `cancel_event` 主动终止（区别于自然退出与超时）。
    cancelled: bool = False


@dataclass(frozen=True, slots=True)
class ExecutorStatus:
    """执行器状态，供 `/sandbox` 与 banner 展示。`kind` 是请求的环境名。"""

    kind: str
    workdir: str
    detail: str


class Executor(Protocol):
    """命令执行器：在 `workdir` 内跑一条命令。实现必须同步、可重入。

    `name` / `workdir` 声明为只读属性，这样 `@dataclass(frozen=True)` 的实现
    （字段在类型层面是只读的）也能满足协议。

    `on_output` 按行回调增量输出（用于终端回显）；`cancel_event` 置位时终止进程树。
    两者都可选，不传时行为与一次性收集完全一致。
    """

    @property
    def name(self) -> str: ...

    @property
    def workdir(self) -> str: ...

    def run(
        self,
        command: str,
        *,
        timeout: int,
        on_output: Callable[[str], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> ExecResult: ...


@dataclass(frozen=True, slots=True)
class ResolvedExecutor:
    """解析结果：`executor=None` 表示不启用执行（`off` 或环境不可用）。"""

    executor: Executor | None
    status: ExecutorStatus


class ExecutorError(RuntimeError):
    """执行器启动失败（可执行文件缺失等）；命令本身的非零退出不算错误。"""


def decode_output(data: bytes | str | None) -> str:
    """按 UTF-8 解码子进程输出；非法字节替换而不抛错（GBK 控制台、二进制日志）。"""
    if data is None:
        return ""
    if isinstance(data, str):
        return data
    return data.decode("utf-8", errors="replace")


def run_capture(
    args: Sequence[str] | str,
    *,
    cwd: str | Path | None = None,
    timeout: int,
    shell: bool = False,
    on_output: Callable[[str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> ExecResult:
    """跑子进程并合并 stdout / stderr；超时转成 `exit_code=124`（与 GNU timeout 一致）。

    统一约定：UTF-8 解码 + 替换非法字节、`stdin=DEVNULL`（执行器无 PTY，交互命令必须靠
    非交互参数）、Windows 隐藏控制台窗口。可执行文件缺失抛 `ExecutorError`。

    `on_output` 按行回调增量输出（只在出现换行时触发，进度条这类不换行的输出不回调）；
    `cancel_event` 置位或超时时终止**整个进程树**（POSIX 进程组 / Windows `taskkill /T`），
    已产生的输出照常返回。
    """
    kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.STDOUT,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "bufsize": 1,
    }
    if sys.platform == "win32":
        kwargs["creationflags"] = CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
    else:
        # 自成进程组，终止时能连带所有后代。
        kwargs["start_new_session"] = True
    try:
        proc = subprocess.Popen(
            args,
            cwd=None if cwd is None else str(cwd),
            shell=shell,
            **kwargs,
        )
    except FileNotFoundError as exc:
        raise ExecutorError(str(exc)) from exc

    chunks: list[str] = []

    def _read() -> None:
        stream = proc.stdout
        if stream is None:
            return
        for line in stream:
            chunks.append(line)
            if on_output is not None:
                try:
                    on_output(line)
                except Exception:  # noqa: BLE001, S110 - 回调失败不能中断读取
                    pass

    reader = threading.Thread(target=_read, name="run-capture-reader", daemon=True)
    reader.start()

    limit = max(int(timeout), 1)
    deadline = time.monotonic() + limit
    timed_out = False
    cancelled = False
    while True:
        try:
            proc.wait(timeout=0.1)
            break
        except subprocess.TimeoutExpired:
            pass
        if cancel_event is not None and cancel_event.is_set():
            cancelled = True
            break
        if time.monotonic() >= deadline:
            timed_out = True
            break

    if timed_out or cancelled:
        _terminate(proc)

    reader.join(timeout=5)
    output = "".join(chunks).rstrip()
    if cancelled:
        suffix = "[命令已被用户中断]"
        return ExecResult(
            output=f"{output}\n{suffix}" if output else suffix,
            exit_code=130,
            cancelled=True,
        )
    if timed_out:
        suffix = f"[命令超时：超过 {timeout} 秒被终止]"
        return ExecResult(output=f"{output}\n{suffix}" if output else suffix, exit_code=124)
    return ExecResult(output=output, exit_code=proc.returncode if proc.returncode is not None else -1)


def _terminate(proc: subprocess.Popen[str]) -> None:
    """结束子进程及其全部后代；先杀进程树，失败再退回 `proc.kill()`。

    `proc.kill()` 只结束直接子进程：Windows 上那通常是 `cmd.exe`，POSIX 上
    紧跟的 `sh -c` 后代同样会残留。因此需要用进程组（POSIX）或 `taskkill /T`（Windows）。
    """
    if proc.poll() is not None:
        return
    if sys.platform == "win32":
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                check=False,
                creationflags=CREATE_NO_WINDOW,
                timeout=10,
            )
        except (OSError, subprocess.SubprocessError):
            proc.kill()
    else:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            proc.kill()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()


def resolve_executor(settings: Any, paths: Any) -> ResolvedExecutor:
    """按 `GAI_EXECUTOR` 解析执行器；环境缺失时降级为 `off` 并把原因写进 `status.detail`。

    - `off`：不启用执行，`execute` 工具不出现；
    - `auto`：三平台统一选 `host`（WSL 里常缺 node/npm，且 `/mnt` 上装依赖慢）；
    - 显式 `wsl` / `docker` / `lima`：只做可用性检查，失败不抛异常。
    """
    from . import docker as docker_mod
    from . import host as host_mod
    from . import lima as lima_mod
    from . import wsl as wsl_mod

    choice = str(getattr(settings, "executor", "auto") or "auto").strip().lower()
    if choice in {"off", "none"}:
        return ResolvedExecutor(None, ExecutorStatus("off", "", "已关闭（GAI_EXECUTOR=off）"))
    if choice == "auto":
        choice = "host"

    workspace = Path(paths.workspace_root)
    if choice == "host":
        executor = host_mod.HostExecutor(workdir=str(workspace))
        return ResolvedExecutor(executor, ExecutorStatus("host", executor.workdir, _host_detail()))
    if choice == "wsl":
        return _resolve_wsl(wsl_mod, settings, workspace)
    if choice == "docker":
        return _resolve_docker(docker_mod, settings, workspace)
    if choice == "lima":
        return _resolve_lima(lima_mod, settings)
    return ResolvedExecutor(
        None,
        ExecutorStatus(choice, "", f"未知执行器：{choice}（可选 auto/host/wsl/docker/lima/off）"),
    )


def _host_detail() -> str:
    """host 模式下说明 node/npm 是否可用，让用户自行判断 `npm install` 会不会失败。"""
    import shutil

    found = [
        f"{name} {shutil.which(binary)}"
        for name, binary in (("node", "node"), ("npm", "npm"))
        if shutil.which(binary)
    ]
    missing = [
        name for name, binary in (("node", "node"), ("npm", "npm")) if not shutil.which(binary)
    ]
    parts: list[str] = []
    if found:
        parts.append("已检测到 " + " / ".join(found))
    if missing:
        parts.append("未检测到 " + " / ".join(missing))
    return "；".join(parts)


def _resolve_wsl(wsl_mod: Any, settings: Any, workspace: Path) -> ResolvedExecutor:
    import shutil

    if sys.platform != "win32":
        return ResolvedExecutor(None, ExecutorStatus("wsl", "", "wsl 执行器仅在 Windows 上可用"))
    if not (shutil.which("wsl") or shutil.which("wsl.exe")):
        return ResolvedExecutor(None, ExecutorStatus("wsl", "", "未找到 wsl.exe"))
    try:
        workdir = wsl_mod.map_workspace(workspace, distro=settings.wsl_distro)
    except (ValueError, OSError) as exc:
        return ResolvedExecutor(None, ExecutorStatus("wsl", "", f"无法映射工作区路径：{exc}"))
    executor = wsl_mod.WslExecutor(workdir=workdir, distro=settings.wsl_distro)
    distro = settings.wsl_distro or "默认发行版"
    return ResolvedExecutor(executor, ExecutorStatus("wsl", workdir, f"发行版：{distro}"))


def _resolve_docker(docker_mod: Any, settings: Any, workspace: Path) -> ResolvedExecutor:
    import shutil

    if not shutil.which("docker"):
        return ResolvedExecutor(None, ExecutorStatus("docker", "", "未找到 docker 可执行文件"))
    probe = run_capture(["docker", "info", "--format", "{{.ServerVersion}}"], timeout=10)
    if probe.exit_code != 0:
        return ResolvedExecutor(
            None, ExecutorStatus("docker", "", f"docker 守护进程不可用：{probe.output[:200]}")
        )
    executor = docker_mod.DockerExecutor(host_workdir=str(workspace), image=settings.docker_image)
    detail = f"镜像：{settings.docker_image}；每次执行都是新容器"
    return ResolvedExecutor(executor, ExecutorStatus("docker", executor.workdir, detail))


def _resolve_lima(lima_mod: Any, settings: Any) -> ResolvedExecutor:
    import shutil

    if not shutil.which("limactl"):
        return ResolvedExecutor(None, ExecutorStatus("lima", "", "未找到 limactl"))
    workdir = settings.lima_workdir or lima_mod.DEFAULT_WORKDIR
    executor = lima_mod.LimaExecutor(workdir=workdir, instance=settings.lima_instance)
    detail = (
        f"实例：{settings.lima_instance}；"
        "lima 模式下实例内文件与宿主机工作区不同步，产物不会出现在 workspace/"
    )
    return ResolvedExecutor(executor, ExecutorStatus("lima", workdir, detail))
