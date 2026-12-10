"""配置文件路径：用户级 `~/.gaca` 与项目级 `<cwd>/.gaca`。"""

from __future__ import annotations

from pathlib import Path

CONFIG_DIR_NAME = ".gaca"
CONFIG_FILE_NAME = "config.json"


def user_config_dir() -> Path:
    """用户级配置目录（跨平台：Windows 下同样落在用户主目录）。"""
    return Path.home() / CONFIG_DIR_NAME


def user_config_path() -> Path:
    """用户级配置文件，作为所有项目的基准配置。"""
    return user_config_dir() / CONFIG_FILE_NAME


def project_config_path(cwd: Path | None = None) -> Path:
    """项目级配置文件，覆盖用户级同名键；不存在时忽略。"""
    return (cwd or Path.cwd()) / CONFIG_DIR_NAME / CONFIG_FILE_NAME
