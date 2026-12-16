"""运行时路径解析：把工作区、状态目录、会话库、两层记忆一次算清。

`config` 层不 import 上层业务模块；本模块只依赖 `paths` 与 `settings`。
CLI 在解析完 `--workspace` 后调用 `resolve_runtime_paths()`，结果全链路传递，
避免 `cli/`、`agents/` 各自对 `Path.cwd()` 做隐式解析。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .paths import (
    ARTIFACTS_DIR_NAME,
    LOGS_DIR_NAME,
    global_memory_dir,
    project_agents_dir,
    project_memory_dir,
    project_skills_dir,
    project_state_dir,
    user_agents_dir,
    user_skills_dir,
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
    #: 命令完整输出等临时文件；映射为虚拟路径 `/logs/`，不在工作区内。
    logs_dir: Path
    #: 压缩历史、大工具结果与 blob offload；映射为虚拟路径 `/artifacts/`。
    artifacts_dir: Path
    #: 用户自定义技能；映射为虚拟路径 `/skills/user/`。
    user_skills: Path
    #: 项目级技能；映射为虚拟路径 `/skills/project/`。
    project_skills: Path
    #: 用户自定义子 Agent 定义目录：`~/.gaca/agents/`。
    user_agents: Path
    #: 项目级子 Agent 定义目录：`<项目根>/.gaca/agents/`。
    project_agents: Path


def resolve_runtime_paths(
    *, settings: Settings, workspace_arg: Path | None = None
) -> RuntimePaths:
    """按 `--workspace` > `Settings.workspace_dir` > 启动目录的优先级解析路径。

    缺省工作区就是启动目录（`project_root`）：用户说「建个项目」时产物落在用户眼前，
    而不是藏进 `~/.gaca` 状态目录。`~/.gaca` 只放配置、会话库与记忆，对用户不可见。
    `workspace_root` 只解析不创建；目录在智能体首次写入时落地。
    """
    project_root = (workspace_arg or Path.cwd()).expanduser().resolve()

    state_dir = _from_root(project_root, settings.state_dir) or project_state_dir(
        project_root
    )
    # 显式配置 GAI_WORKSPACE_DIR 时按项目根解析，否则就是启动目录本身。
    workspace_root = _from_root(project_root, settings.workspace_dir) or project_root
    session_db = resolve_session_db(
        settings.session_db, state_dir=state_dir, project_root=project_root
    )
    project_memory = project_memory_dir(project_root)
    global_memory = global_memory_dir()
    # 状态子目录，跟 `GAI_STATE_DIR` 走；只在真正落盘时创建。
    logs_dir = state_dir / LOGS_DIR_NAME
    artifacts_dir = state_dir / ARTIFACTS_DIR_NAME
    user_skills = user_skills_dir()
    project_skills = project_skills_dir(project_root)
    user_agents = user_agents_dir()
    project_agents = project_agents_dir(project_root)

    # 工作区不预建：用户没说要建项目时不应凭空多出一个空目录，
    # 首次 write 时由 FilesystemBackend 自动创建。
    state_dir.mkdir(parents=True, exist_ok=True)
    if settings.memory_enabled:
        project_memory.mkdir(parents=True, exist_ok=True)
        global_memory.mkdir(parents=True, exist_ok=True)
    # 技能源目录必须先存在：deepagents 读不到源目录时会把错误写进系统提示的
    # `<skill_load_warnings>`，用户每次启动都会看到一条无意义的告警。
    # 这两个目录在 `~/.gaca` 与 `.gaca/` 下，不是工作区，不违反「工作区不预建」。
    user_skills.mkdir(parents=True, exist_ok=True)
    project_skills.mkdir(parents=True, exist_ok=True)
    # 子 Agent 目录同理：不存在只是「没有自定义子 Agent」，不该每次启动刷告警。
    user_agents.mkdir(parents=True, exist_ok=True)
    project_agents.mkdir(parents=True, exist_ok=True)

    return RuntimePaths(
        project_root=project_root,
        workspace_root=workspace_root,
        state_dir=state_dir,
        session_db=session_db,
        project_memory=project_memory,
        global_memory=global_memory,
        logs_dir=logs_dir,
        artifacts_dir=artifacts_dir,
        user_skills=user_skills,
        project_skills=project_skills,
        user_agents=user_agents,
        project_agents=project_agents,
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
