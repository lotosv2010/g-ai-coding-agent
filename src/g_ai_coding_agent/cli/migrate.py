"""一次性迁移：把旧版落在工作区里的会话库与记忆搬到 `~/.gaca`。

旧版把系统状态和用户产物混在 `<workspace_root>/` 里：

- `<workspace_root>/sessions.db`（+ `-wal/-shm/-journal`）→ 项目状态目录
- `<workspace_root>/memory/SOUL.md`、`USER.md` → 全局记忆
- `<workspace_root>/memory/AGENTS.md`、`TOOLS.md`、`MEMORY.md`、`notes/` → 项目记忆

迁移是显式、幂等、不删数据的：目标已存在就跳过；源文件只在移动成功后消失；
旧目录清空才删除。规格见 `docs/specs/009-directory-layout.md`。
"""

from __future__ import annotations

import shutil
from pathlib import Path

from g_ai_coding_agent.config import RuntimePaths

from .render import console, print_error, print_info

#: 旧布局里会话库与记忆目录名（与当时的硬编码一致）。
SESSION_DB_NAME = "sessions.db"
MEMORY_DIR_NAME = "memory"

#: SQLite 的旁路文件；必须跟主库一起搬，否则可能读到不一致状态。
SQLITE_SUFFIXES = ("-wal", "-shm", "-journal")

#: 旧 `memory/` 下的文件归属：全局两个、项目三个，其余（含 `notes/`）原地判定。
GLOBAL_FILES = ("SOUL.md", "USER.md")
PROJECT_FILES = ("AGENTS.md", "TOOLS.md", "MEMORY.md")
NOTES_DIR_NAME = "notes"


def run_migrate(paths: RuntimePaths) -> None:
    """迁移当前项目工作区内的旧状态；重复执行只打印「无需迁移」。"""
    workspace = paths.workspace_root
    console.print(f"[bold]检查旧布局[/] {workspace}")
    if not workspace.is_dir():
        print_info("工作区目录不存在，无需迁移。")
        return

    moved = _migrate_session_db(paths)
    moved += _migrate_memory(paths)

    if not moved:
        print_info("无需迁移。")
        return
    console.print()
    console.print("[bold green]迁移完成[/]")
    print_info(f"会话库：{paths.session_db or '（内存库）'}")
    print_info(f"项目记忆：{paths.project_memory}")
    print_info(f"全局记忆：{paths.global_memory}")


# ---------- 会话库 ----------


def _migrate_session_db(paths: RuntimePaths) -> int:
    """搬 `sessions.db` 及旁路文件；被占用时提示关闭其他 gaca 后重试。"""
    source = paths.workspace_root / SESSION_DB_NAME
    target = paths.session_db
    if target is None:
        if source.exists():
            print_info("当前配置为内存会话库（GAI_SESSION_DB=:memory:），跳过会话库迁移。")
        return 0
    if not source.exists():
        return 0
    if target.exists():
        _skip(source, target, "目标已存在")
        return 0

    try:
        _move(source, target)
    except OSError as exc:
        # Windows 上 sqlite 连接未关会锁住文件；源保持不动，可以稍后重跑。
        print_error(f"会话库迁移失败：{exc}")
        print_info("请关闭其他正在运行的 gaca 后重试；源文件未改动。")
        return 0

    moved = 1
    for suffix in SQLITE_SUFFIXES:
        sidecar_source = source.with_name(source.name + suffix)
        if not sidecar_source.exists():
            continue
        sidecar_target = target.with_name(target.name + suffix)
        if sidecar_target.exists():
            _skip(sidecar_source, sidecar_target, "目标已存在")
            continue
        try:
            _move(sidecar_source, sidecar_target)
        except OSError as exc:
            print_error(f"{sidecar_source.name} 迁移失败：{exc}")
            continue
        moved += 1
    return moved


# ---------- 记忆 ----------


def _migrate_memory(paths: RuntimePaths) -> int:
    """按归属拆分旧记忆目录：`SOUL/USER` 去全局，其余去项目。"""
    old_dir = paths.workspace_root / MEMORY_DIR_NAME
    if not old_dir.is_dir():
        return 0

    moved = 0
    for entry in sorted(old_dir.iterdir()):
        if entry.name in GLOBAL_FILES:
            moved += _move_entry(entry, paths.global_memory / entry.name)
        elif entry.name in PROJECT_FILES:
            moved += _move_entry(entry, paths.project_memory / entry.name)
        elif entry.name == NOTES_DIR_NAME and entry.is_dir():
            moved += _migrate_notes(entry, paths.project_memory / NOTES_DIR_NAME)
        else:
            print_info(f"保留  {entry.name}（未知条目，未迁移）")

    _remove_if_empty(old_dir)
    return moved


def _migrate_notes(old_dir: Path, target_dir: Path) -> int:
    """逐日笔记按文件搬运，保留原有日期文件名。"""
    moved = 0
    for note in sorted(old_dir.iterdir()):
        if not note.is_file():
            print_info(f"保留  {NOTES_DIR_NAME}/{note.name}（非文件，未迁移）")
            continue
        moved += _move_entry(note, target_dir / note.name)
    _remove_if_empty(old_dir)
    return moved


def _move_entry(source: Path, target: Path) -> int:
    """单个条目迁移；已存在则跳过并说明，失败不中断其余文件。"""
    if target.exists():
        _skip(source, target, "目标已存在")
        return 0
    try:
        _move(source, target)
    except OSError as exc:
        print_error(f"迁移 {source.name} 失败：{exc}")
        return 0
    print_info(f"移动  {source} → {target}")
    return 1


# ---------- 基础操作 ----------


def _move(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        source.replace(target)
    except OSError:
        # 跨盘（`~/.gaca` 与项目不在同一分区）时 `replace` 会失败，改用复制后删源。
        shutil.move(str(source), str(target))


def _skip(source: Path, target: Path, reason: str) -> None:
    print_info(f"跳过  {source}（{reason}：{target}）")


def _remove_if_empty(directory: Path) -> None:
    """旧目录只在确实空了才删；还有未迁移内容时保留并提示。"""
    if not directory.is_dir():
        return
    if any(directory.iterdir()):
        print_info(f"保留  {directory}（仍有未迁移条目）")
        return
    try:
        directory.rmdir()
    except OSError as exc:
        print_info(f"无法删除空目录 {directory}：{exc}")
