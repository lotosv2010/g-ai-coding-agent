"""命令执行的 deepagents 后端与审批配置。

`SandboxExecBackend` 与 deepagents 自带的 `LocalShellBackend` 同形：
`FilesystemBackend` 提供文件方法（落宿主机工作区），`SandboxBackendProtocol` 让
`supports_execution()` 为 True，`execute` 工具自动出现在模型工具列表里；
真正的命令委托给 `runtime` 包里的可插拔执行器，本模块不认识 wsl / docker / lima。

这是 `agents/` 包里第三个 deepagents 导入点（另外两个是 `assembly.py` 与 `memory.py`）。
"""

from __future__ import annotations

import asyncio
from typing import Any

from deepagents.backends import FilesystemBackend
from deepagents.backends.protocol import ExecuteResponse, SandboxBackendProtocol

from g_ai_coding_agent.config.defaults import DEFAULT_APPROVAL, EXECUTE_TIMEOUT_SECONDS
from g_ai_coding_agent.runtime import Executor, ExecutorError, requires_approval

__all__ = ["MAX_OUTPUT_CHARS", "SandboxExecBackend", "build_execute_interrupt_on"]

#: 单条命令输出上限；超出部分截断并提示落盘，避免撑爆上下文。
MAX_OUTPUT_CHARS = 100_000

#: deepagents 对单条命令的硬上限（与 `FilesystemMiddleware._max_execute_timeout` 一致）。
MAX_TIMEOUT_SECONDS = 3600


class SandboxExecBackend(FilesystemBackend, SandboxBackendProtocol):
    """文件落宿主机工作区，命令交给 `executor` 执行。"""

    def __init__(
        self,
        root_dir: str,
        *,
        executor: Executor,
        timeout: int = EXECUTE_TIMEOUT_SECONDS,
        max_output_chars: int = MAX_OUTPUT_CHARS,
        virtual_mode: bool = True,
    ) -> None:
        super().__init__(root_dir=root_dir, virtual_mode=virtual_mode)
        self.executor = executor
        self.timeout = timeout
        self.max_output_chars = max_output_chars

    @property
    def id(self) -> str:
        return f"exec:{self.executor.name}"

    def execute(self, command: str, *, timeout: int | None = None) -> ExecuteResponse:
        """执行命令；超时与可执行文件缺失都转成普通结果，不向图里抛异常。"""
        limit = self.timeout if timeout is None else int(timeout)
        limit = min(max(limit, 1), MAX_TIMEOUT_SECONDS)
        try:
            result = self.executor.run(command, timeout=limit)
        except ExecutorError as exc:
            return ExecuteResponse(output=f"执行环境不可用：{exc}", exit_code=127)

        output = result.output
        truncated = result.truncated
        if len(output) > self.max_output_chars:
            output = output[: self.max_output_chars]
            output += (
                f"\n[输出超过 {self.max_output_chars} 字符已截断；"
                "把输出重定向到工作区内的日志文件，再用 read_file 查看]"
            )
            truncated = True
        return ExecuteResponse(output=output, exit_code=result.exit_code, truncated=truncated)

    async def aexecute(self, command: str, *, timeout: int | None = None) -> ExecuteResponse:
        return await asyncio.to_thread(self.execute, command, timeout=timeout)


def build_execute_interrupt_on(
    *, workdir: str, approval: str = DEFAULT_APPROVAL
) -> dict[str, Any] | None:
    """构造 `create_deep_agent(interrupt_on=...)` 的配置；`never` 时返回 None。

    `when` 在中断与恢复时各调一次，因此只读命令字符串（`requires_approval` 是纯函数）。
    """
    policy = (approval or DEFAULT_APPROVAL).strip().lower()
    if policy == "never":
        return None

    def _command(tool_call: dict[str, Any]) -> str:
        args = tool_call.get("args") or {}
        return str(args.get("command", "")) if isinstance(args, dict) else ""

    def _when(request: Any) -> bool:
        return requires_approval(_command(request.tool_call), workdir, policy) is not None

    def _describe(tool_call: dict[str, Any], state: Any, runtime: Any) -> str:
        command = _command(tool_call)
        reason = requires_approval(command, workdir, policy) or "需要确认"
        return f"命令：{command}\n原因：{reason}"

    return {
        "execute": {
            "allowed_decisions": ["approve", "reject"],
            "when": _when,
            "description": _describe,
        }
    }
