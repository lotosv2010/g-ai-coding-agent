"""配置文件与运行时目录路径：用户级 `~/.gaca`、项目级 `<项目根>/.gaca`。

本模块不依赖配置层其他模块，供 `store` / `settings` / `layout` 共用，避免循环导入。
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

CONFIG_DIR_NAME = ".gaca"
CONFIG_FILE_NAME = "config.json"
GLOBAL_MEMORY_DIR_NAME = "memory"
PROJECTS_DIR_NAME = "projects"
#: stdio MCP 子进程的缺省 cwd 在状态目录下的子目录名。
MCP_DIR_NAME = "mcp"
#: 命令完整输出等临时文件的存放目录名（状态目录下，不落工作区）。
LOGS_DIR_NAME = "logs"
#: 压缩历史、大工具结果与二进制 blob 的存放目录名（状态目录下，不落工作区）。
ARTIFACTS_DIR_NAME = "artifacts"
#: 技能目录名：`~/.gaca/skills/` 与 `<项目根>/.gaca/skills/`，每个技能一个子目录。
SKILLS_DIR_NAME = "skills"
#: 子 Agent 定义目录名：`~/.gaca/agents/` 与 `<项目根>/.gaca/agents/`，一个文件一个子 Agent。
AGENTS_DIR_NAME = "agents"

#: 项目 key 长度上限；超出时截断并追加哈希后缀。
_MAX_KEY_LEN = 64

#: 当前进程的项目根；由 CLI 在解析 `--workspace` 后设置。
_project_root: Path | None = None


def set_project_root(root: Path | None) -> None:
    """设置当前项目根；`None` 表示回落到进程当前目录。"""
    global _project_root
    _project_root = root.expanduser().resolve() if root is not None else None


def get_project_root() -> Path:
    """当前项目根；未显式设置时为进程当前目录。"""
    return _project_root or Path.cwd()


def user_config_dir() -> Path:
    """用户级配置目录（跨平台：Windows 下同样落在用户主目录）。"""
    return Path.home() / CONFIG_DIR_NAME


def user_config_path() -> Path:
    """用户级配置文件，作为所有项目的基准配置。"""
    return user_config_dir() / CONFIG_FILE_NAME


def project_config_path(cwd: Path | None = None) -> Path:
    """项目级配置文件，覆盖用户级同名键；不存在时忽略。"""
    return (cwd or get_project_root()) / CONFIG_DIR_NAME / CONFIG_FILE_NAME


def global_memory_dir() -> Path:
    """跨项目复用的全局记忆目录：`~/.gaca/memory/`。"""
    return user_config_dir() / GLOBAL_MEMORY_DIR_NAME


def user_skills_dir() -> Path:
    """用户自定义技能目录：`~/.gaca/skills/<name>/SKILL.md`，跨项目复用。"""
    return user_config_dir() / SKILLS_DIR_NAME


def project_skills_dir(root: Path) -> Path:
    """项目级技能目录：`<项目根>/.gaca/skills/`，跟随仓库分发。"""
    return root / CONFIG_DIR_NAME / SKILLS_DIR_NAME


def user_agents_dir() -> Path:
    """用户自定义子 Agent 目录：`~/.gaca/agents/<name>.md`，跨项目复用。"""
    return user_config_dir() / AGENTS_DIR_NAME


def project_agents_dir(root: Path) -> Path:
    """项目级子 Agent 目录：`<项目根>/.gaca/agents/`，跟随仓库分发。"""
    return root / CONFIG_DIR_NAME / AGENTS_DIR_NAME


def projects_root() -> Path:
    """按项目隔离的状态根：`~/.gaca/projects/`。"""
    return user_config_dir() / PROJECTS_DIR_NAME


def project_key(root: Path) -> str:
    """把项目根绝对路径清洗成目录名，规则见 `docs/pitfalls.md`。"""
    text = str(root.expanduser().resolve())
    slug = re.sub(r"[^A-Za-z0-9._-]", "-", text).strip("-")
    if not slug:
        return f"root-{_digest(text)}"
    if len(slug) > _MAX_KEY_LEN:
        head = slug[: _MAX_KEY_LEN - 9].rstrip("-")
        return f"{head}-{_digest(text)}"
    return slug


def project_state_dir(root: Path) -> Path:
    """项目状态目录：`~/.gaca/projects/<key>/`。"""
    return projects_root() / project_key(root)


def project_memory_dir(root: Path) -> Path:
    """项目记忆目录：`<state_dir>/memory/`。"""
    return project_state_dir(root) / GLOBAL_MEMORY_DIR_NAME


def _digest(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:8]
