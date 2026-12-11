"""命令执行器：把「在工作区里跑一条 shell 命令」抽象成可插拔的实现。

四种环境（`host` / `wsl` / `docker` / `lima`）只共享这一个接口，
`agents/sandbox.py` 的 `SandboxExecBackend` 只认 `Executor`，不关心具体跑在哪。
自动探测与容错都在 `resolve_executor()`：环境缺失时返回 `executor=None` 并把原因写进
`status.detail`，启动不因缺依赖中断。

本包只依赖 `config`，**不 import `deepagents`**。规格见 `docs/specs/010-command-execution.md`。
"""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Sequence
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


@dataclass(frozen=True, slots=True)
class ExecResult:
    """一次命令执行的原始结果；截断由上层（沙盒后端）决定。"""

    output: str
    exit_code: int
    truncated: bool = False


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
    """

    @property
    def name(self) -> str: ...

    @property
    def workdir(self) -> str: ...

    def run(self, command: str, *, timeout: int) -> ExecResult: ...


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
) -> ExecResult:
    """跑子进程并合并 stdout / stderr；超时转成 `exit_code=124`（与 GNU timeout 一致）。

    统一约定：UTF-8 解码 + 替换非法字节、`stdin=DEVNULL`（执行器无 PTY，交互命令必须靠
    非交互参数）、Windows 隐藏控制台窗口。可执行文件缺失抛 `ExecutorError`。
    """
    kwargs: dict[str, Any] = {"stdin": subprocess.DEVNULL}
    if sys.platform == "win32":
        kwargs["creationflags"] = CREATE_NO_WINDOW
    try:
        completed = subprocess.run(
            args,
            cwd=None if cwd is None else str(cwd),
            capture_output=True,
            check=False,
            timeout=max(int(timeout), 1),
            shell=shell,
            **kwargs,
        )
    except subprocess.TimeoutExpired as exc:
        output = decode_output(exc.stdout) + decode_output(exc.stderr)
        output = output.rstrip()
        suffix = f"[命令超时：超过 {timeout} 秒被终止]"
        return ExecResult(output=f"{output}\n{suffix}" if output else suffix, exit_code=124)
    except FileNotFoundError as exc:
        raise ExecutorError(str(exc)) from exc

    output = (decode_output(completed.stdout) + decode_output(completed.stderr)).strip()
    return ExecResult(output=output, exit_code=completed.returncode)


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
