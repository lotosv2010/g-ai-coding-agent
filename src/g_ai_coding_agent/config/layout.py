"""运行时路径解析：把工作区、状态目录、会话库、两层记忆一次算清。

`config` 层不 import 上层业务模块；本模块只依赖 `paths` 与 `settings`。
CLI 在解析完 `--workspace` 后调用 `resolve_runtime_paths()`，结果全链路传递，
避免 `cli/`、`agents/` 各自对 `Path.cwd()` 做隐式解析。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .paths import (
    WORKSPACE_DIR_NAME,
    global_memory_dir,
    project_memory_dir,
    project_state_dir,
)
from .settings import Settings


@dataclass(frozen=True, slots=True)
class RuntimePaths:
    """一次解析得到的全部运行时目录；`session_db=None` 表示内存库。"""

    project_root: Path
    workspace_root: Path
    state_dir: Path
    session_db: Path | None
    project_memory: Path
    global_memory: Path


def resolve_runtime_paths(
    *, settings: Settings, workspace_arg: Path | None = None
) -> RuntimePaths:
    """按 `--workspace` > `Settings.workspace_dir` > 默认推导的优先级解析路径。

    缺省工作区是 `<state_dir>/workspace`：启动目录只提供项目根（项目级配置与状态目录的 key），
    gaca 不往里写文件。`workspace_root` 只解析不创建；目录在智能体首次写入时落地。
    """
    project_root = (workspace_arg or Path.cwd()).expanduser().resolve()

    state_dir = _from_root(project_root, settings.state_dir) or project_state_dir(
        project_root
    )
    if workspace_arg is not None:
        workspace_root = project_root
    else:
        # 缺省落在状态目录下，避免智能体的临时脚本、浏览器 profile 污染启动目录；
        # 显式配置 GAI_WORKSPACE_DIR 时按项目根解析。
        workspace_root = _from_root(
            project_root, settings.workspace_dir
        ) or (state_dir / WORKSPACE_DIR_NAME)
    session_db = resolve_session_db(
        settings.session_db, state_dir=state_dir, project_root=project_root
    )
    project_memory = project_memory_dir(project_root)
    global_memory = global_memory_dir()

    # 工作区不预建：用户没说要建项目时不应凭空多出一个空目录，
    # 首次 write 时由 FilesystemBackend 自动创建。
    state_dir.mkdir(parents=True, exist_ok=True)
    if settings.memory_enabled:
        project_memory.mkdir(parents=True, exist_ok=True)
        global_memory.mkdir(parents=True, exist_ok=True)

    return RuntimePaths(
        project_root=project_root,
        workspace_root=workspace_root,
        state_dir=state_dir,
        session_db=session_db,
        project_memory=project_memory,
        global_memory=global_memory,
    )


def resolve_session_db(
    raw: Path | None, *, state_dir: Path, project_root: Path
) -> Path | None:
    """解析会话库：`None` 用状态目录默认值，`:memory:` 走内存库，相对路径按项目根。"""
    if raw is None:
        return state_dir / "sessions.db"
    text = str(raw).strip()
    if text in {":memory:", "memory:"}:
        return None
    path = Path(text).expanduser()
    if not path.is_absolute():
        path = project_root / path
    path = path.resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _from_root(root: Path, raw: Path | None) -> Path | None:
    """把配置里的相对路径按项目根解析；未配置时返回 `None`。"""
    if raw is None:
        return None
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        candidate = root / candidate
    return candidate.resolve()


__all__ = ["RuntimePaths", "resolve_runtime_paths", "resolve_session_db"]
