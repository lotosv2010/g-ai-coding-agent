"""配置层：环境变量与配置文件统一装配为 `Settings`。

只依赖 pydantic-settings / pydantic，不 import 任何业务模块。

- `paths`：配置与状态目录路径（`~/.gaca`、项目级 `.gaca`、`~/.gaca/projects/<key>`）
- `models`：落盘配置的 Pydantic 模型
- `store`：配置文件读写、合并与原子保存
- `settings`：`Settings`（含配置文件来源）与进程内单例
- `layout`：`RuntimePaths` 与运行时路径解析
"""

from __future__ import annotations

from .layout import RuntimePaths, resolve_runtime_paths, resolve_session_db
from .models import BUILTIN_PROVIDERS, CustomProvider, GacaConfig, ProviderName
from .paths import (
    get_project_root,
    global_memory_dir,
    project_config_path,
    project_key,
    project_memory_dir,
    project_state_dir,
    set_project_root,
    user_config_path,
)
from .settings import Settings, get_settings
from .store import (
    ConfigError,
    ConfigScope,
    is_configured,
    load_scope_config,
    save_config,
)

__all__ = [
    "BUILTIN_PROVIDERS",
    "ConfigError",
    "ConfigScope",
    "CustomProvider",
    "GacaConfig",
    "ProviderName",
    "RuntimePaths",
    "Settings",
    "get_project_root",
    "get_settings",
    "global_memory_dir",
    "is_configured",
    "load_scope_config",
    "project_config_path",
    "project_key",
    "project_memory_dir",
    "project_state_dir",
    "resolve_runtime_paths",
    "resolve_session_db",
    "save_config",
    "set_project_root",
    "user_config_path",
]
