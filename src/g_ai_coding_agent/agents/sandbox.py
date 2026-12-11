"""命令执行的 deepagents 后端与审批配置。

`SandboxExecBackend` 与 deepagents 自带的 `LocalShellBackend` 同形：
`FilesystemBackend` 提供文件方法（落宿主机工作区），`SandboxBackendProtocol` 让
`supports_execution()` 为 True，`execute` 工具自动出现在模型工具列表里；
真正的命令委托给 `runtime` 包里的可插拔执行器，本模块不认识 wsl / docker / lima。

这是 `agents/` 包里第三个 deepagents 导入点（另外两个是 `assembly.py` 与 `memory.py`）。
"""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from deepagents.backends import FilesystemBackend
from deepagents.backends.protocol import ExecuteResponse, SandboxBackendProtocol

from g_ai_coding_agent.config.defaults import DEFAULT_APPROVAL, EXECUTE_TIMEOUT_SECONDS
from g_ai_coding_agent.runtime import Executor, ExecutorError, requires_approval

logger = logging.getLogger(__name__)

__all__ = [
    "LOGS_VIRTUAL_DIR",
    "MAX_OUTPUT_CHARS",
    "SandboxExecBackend",
    "build_execute_interrupt_on",
]

#: 完整命令输出的虚拟目录，映射到状态目录下的 `logs/`；工作区不留临时日志。
LOGS_VIRTUAL_DIR = "/logs"

#: 单条命令输出上限；超出部分截断并把完整输出落盘，避免撑爆上下文。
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
        logs_dir: str | Path | None = None,
        virtual_mode: bool = True,
    ) -> None:
        super().__init__(root_dir=root_dir, virtual_mode=virtual_mode)
        self.executor = executor
        self.timeout = timeout
        self.max_output_chars = max_output_chars
        # 完整输出的宿主目录（状态目录下），经虚拟路径 `/logs/` 暴露给文件工具。
        self.logs_dir = Path(logs_dir) if logs_dir is not None else None
        # 由 CLI 的 Ctrl+C 路径置位，执行线程轮询后终止进程树。
        self._cancel = threading.Event()

    @property
    def id(self) -> str:
        return f"exec:{self.executor.name}"

    def cancel(self) -> None:
        """请求终止正在执行的命令；线程安全，可在信号处理路径调用。"""
        self._cancel.set()

    def execute(self, command: str, *, timeout: int | None = None) -> ExecuteResponse:
        """执行命令；超时与可执行文件缺失都转成普通结果，不向图里抛异常。

        每条行增量通过 LangGraph 的 `custom` 流回显到终端；没有开 `custom` 流时
        `get_stream_writer()` 是空操作，命令本身不受影响。
        """
        limit = self.timeout if timeout is None else int(timeout)
        limit = min(max(limit, 1), MAX_TIMEOUT_SECONDS)
        self._cancel.clear()
        writer = _stream_writer()
        try:
            result = self.executor.run(
                command,
                timeout=limit,
                on_output=_line_writer(writer),
                cancel_event=self._cancel,
            )
        except ExecutorError as exc:
            return ExecuteResponse(output=f"执行环境不可用：{exc}", exit_code=127)
        finally:
            self._cancel.clear()

        output = result.output
        truncated = result.truncated
        if len(output) > self.max_output_chars:
            hint = self._save_output(output)
            output = output[: self.max_output_chars]
            if hint is None:
                tail = f"输出超过 {self.max_output_chars} 字符已截断，后续内容未能保存"
            else:
                tail = (
                    f"输出超过 {self.max_output_chars} 字符已截断；"
                    f"完整输出已保存到 {hint}，用 read_file 分段查看"
                )
            output += f"\n[{tail}]"
            truncated = True
        return ExecuteResponse(output=output, exit_code=result.exit_code, truncated=truncated)

    def _save_output(self, text: str) -> str | None:
        """把完整输出写到状态目录的日志里，返回虚拟路径；写入失败返回 `None`。

        落盘失败不能影响命令本身：只在提示里说明未能保存。
        """
        if self.logs_dir is None:
            return None
        name = f"exec-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{uuid4().hex[:6]}.log"
        target = self.logs_dir / name
        try:
            self.logs_dir.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
        except OSError:
            logger.warning("命令输出落盘失败：%s", target, exc_info=True)
            return None
        return f"{LOGS_VIRTUAL_DIR}/{name}"

    async def aexecute(self, command: str, *, timeout: int | None = None) -> ExecuteResponse:
        return await asyncio.to_thread(self.execute, command, timeout=timeout)


def _stream_writer() -> Callable[[Any], None] | None:
    """取当前图的 `custom` 流写入器；不在图内运行（如直接单测）时返回 None。"""
    try:
        from langgraph.config import get_stream_writer

        return get_stream_writer()
    except Exception:  # noqa: BLE001 - 无图上下文或旧版 LangGraph
        return None


def _line_writer(writer: Callable[[Any], None] | None) -> Callable[[str], None] | None:
    """把一行增量推给 `custom` 流；流异常不能影响命令本身。"""
    if writer is None:
        return None

    def _emit(line: str) -> None:
        try:
            writer({"kind": "exec-output", "delta": line})
        except Exception:  # noqa: BLE001, S110 - 流异常不能影响命令本身
            pass

    return _emit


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
