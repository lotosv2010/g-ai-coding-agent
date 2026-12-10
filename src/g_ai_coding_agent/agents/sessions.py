"""会话持久化：LangGraph checkpointer + 会话元数据表。

- 对话历史由 `AsyncSqliteSaver` 负责（`thread_id` 为会话键），不自己存消息。
- 会话列表另建 `gaca_sessions` 表：不依赖 langgraph 的 checkpoint 内部表结构，
  也能列出「已建会话但还没发过消息」的条目。
- 规格见 `docs/specs/006-session-memory.md`。
"""

from __future__ import annotations

import sqlite3
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import aiosqlite
from langchain_core.utils.uuid import uuid7
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

__all__ = [
    "CheckpointerHandle",
    "SessionMeta",
    "SessionStore",
    "new_thread_id",
    "open_checkpointer",
    "resolve_db_path",
]

#: 首条用户输入截断长度，避免超长粘贴撑爆列表展示。
PREVIEW_LIMIT = 80

_DDL = """
CREATE TABLE IF NOT EXISTS gaca_sessions (
    thread_id  TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    model      TEXT NOT NULL DEFAULT '',
    preview    TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_gaca_sessions_updated ON gaca_sessions (updated_at DESC);
"""

_TOUCH_SQL = """
INSERT INTO gaca_sessions (thread_id, created_at, updated_at, model, preview)
VALUES (?, ?, ?, ?, ?)
ON CONFLICT(thread_id) DO UPDATE SET
    updated_at = excluded.updated_at,
    model      = CASE WHEN excluded.model != '' THEN excluded.model ELSE gaca_sessions.model END,
    preview    = CASE WHEN gaca_sessions.preview = '' THEN excluded.preview ELSE gaca_sessions.preview END
"""


def new_thread_id() -> str:
    """生成会话 id：UUIDv7 时间有序，便于按 `updated_at` 排序与肉眼排序。"""
    return str(uuid7())


def resolve_db_path(raw: Path) -> Path | None:
    """把配置里的 `GAI_SESSION_DB` 解析成绝对路径；`:memory:` 返回 None。

    相对路径按**当前工作目录**解析——不同目录启动即不同库，这一点写进规格。
    """
    text = str(raw).strip()
    if text in {":memory:", "memory:"}:
        return None
    path = Path(text)
    if not path.is_absolute():
        path = Path.cwd() / path
    path = path.resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


@dataclass(frozen=True, slots=True)
class SessionMeta:
    """会话列表里的一行。时间均为 UTC ISO-8601 字符串。"""

    thread_id: str
    created_at: str
    updated_at: str
    model: str = ""
    preview: str = ""


@dataclass(frozen=True, slots=True)
class CheckpointerHandle:
    """`open_checkpointer` 的产出：saver 本体 + 是否真正落盘。"""

    saver: BaseCheckpointSaver
    persistent: bool
    detail: str = ""


def _now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


class SessionStore:
    """`gaca_sessions` 的读写；与 checkpointer 共用同一个 sqlite 文件。"""

    def __init__(self, conn: aiosqlite.Connection) -> None:
        self._conn = conn

    @classmethod
    @asynccontextmanager
    async def open(cls, db_path: Path | None) -> AsyncIterator[SessionStore]:
        """打开元数据表；`db_path` 为 None（`:memory:` 配置）时用进程内内存库。"""
        conn = await aiosqlite.connect(":memory:" if db_path is None else str(db_path))
        try:
            await conn.executescript(_DDL)
            await conn.commit()
            yield cls(conn)
        finally:
            await conn.close()

    async def touch(
        self,
        thread_id: str,
        *,
        model: str | None = None,
        preview: str | None = None,
    ) -> None:
        """建档或刷新 `updated_at`。

        `model` 传空/None 时保留旧值；`preview` 只在首次为空时写入，
        保证列表里始终是「第一句话」而不是最后一句话。
        """
        now = _now()
        await self._conn.execute(
            _TOUCH_SQL,
            (thread_id, now, now, model or "", (preview or "")[:PREVIEW_LIMIT]),
        )
        # aiosqlite 默认 legacy 事务模式，不显式 commit 表里查不到写不进去的数据。
        await self._conn.commit()

    async def get(self, thread_id: str) -> SessionMeta | None:
        cursor = await self._conn.execute(
            "SELECT thread_id, created_at, updated_at, model, preview"
            " FROM gaca_sessions WHERE thread_id = ?",
            (thread_id,),
        )
        row = await cursor.fetchone()
        await cursor.close()
        return _to_meta(row) if row else None

    async def latest(self) -> SessionMeta | None:
        rows = await self.list(limit=1)
        return rows[0] if rows else None

    async def list(self, limit: int = 20) -> list[SessionMeta]:
        # 同一秒内建多个会话时按 thread_id（uuid7，时间有序）兜底排序。
        cursor = await self._conn.execute(
            "SELECT thread_id, created_at, updated_at, model, preview"
            " FROM gaca_sessions ORDER BY updated_at DESC, thread_id DESC LIMIT ?",
            (limit,),
        )
        rows = await cursor.fetchall()
        await cursor.close()
        return [_to_meta(row) for row in rows]


def _to_meta(row: Any) -> SessionMeta:
    # aiosqlite 的 `Row` 既不是 tuple 也不是 Sequence，只能按位置取值。
    return SessionMeta(
        thread_id=row[0],
        created_at=row[1],
        updated_at=row[2],
        model=row[3],
        preview=row[4],
    )


@asynccontextmanager
async def open_checkpointer(db_path: Path | None) -> AsyncIterator[CheckpointerHandle]:
    """打开 SQLite checkpointer；打不开时降级到内存，不阻断会话。

    打开失败（缺 sqlite 支持、目录不可写等）只在启动阶段处理，调用方内部的
    异常照常向上抛——所以错误捕获只包住 setup，不包住 `yield`。
    """
    if db_path is None:
        yield CheckpointerHandle(
            InMemorySaver(), persistent=False, detail="GAI_SESSION_DB=:memory:"
        )
        return

    stack = AsyncExitStack()
    try:
        saver = await stack.enter_async_context(AsyncSqliteSaver.from_conn_string(str(db_path)))
        await saver.setup()  # 幂等：已建表时什么都不做
    except (ImportError, OSError, sqlite3.Error) as exc:
        await stack.aclose()
        yield CheckpointerHandle(
            InMemorySaver(), persistent=False, detail=f"{db_path} 不可用：{exc}"
        )
        return

    try:
        yield CheckpointerHandle(saver, persistent=True, detail=str(db_path))
    finally:
        # Windows 上不显式关闭会残留 aiosqlite 线程，进程退出时挂起。
        await stack.aclose()
