"""命令执行环境：`host` / `wsl` / `docker` / `lima` 四种可插拔执行器。

对外只需 `resolve_executor(settings, paths)` 与 `is_dangerous` / `requires_approval`；
具体实现见各子模块。本包只依赖 `config`，不 import `deepagents`。
"""

from __future__ import annotations

from .executor import (
    ExecResult,
    Executor,
    ExecutorError,
    ExecutorStatus,
    ResolvedExecutor,
    resolve_executor,
)
from .policy import is_dangerous, requires_approval

__all__ = [
    "ExecResult",
    "Executor",
    "ExecutorError",
    "ExecutorStatus",
    "ResolvedExecutor",
    "is_dangerous",
    "requires_approval",
    "resolve_executor",
]
