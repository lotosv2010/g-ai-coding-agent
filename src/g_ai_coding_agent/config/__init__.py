"""配置层：环境变量与配置文件统一装配为 `Settings`。

只依赖 pydantic-settings / pydantic，不 import 任何业务模块。

- `paths`：配置文件路径（用户级 `~/.gaca`、项目级 `.gaca`）
- `models`：落盘配置的 Pydantic 模型
- `store`：配置文件读写、合并与原子保存
- `settings`：`Settings`（含配置文件来源）与进程内单例
"""

from __future__ import annotations

from .models import BUILTIN_PROVIDERS, CustomProvider, GacaConfig, ProviderName
from .paths import user_config_path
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
    "Settings",
    "get_settings",
    "is_configured",
    "load_scope_config",
    "save_config",
    "user_config_path",
]
