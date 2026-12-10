"""运行配置：环境变量 `GAI_*` + 配置文件，统一装配成 `Settings`。

优先级（高 → 低）：初始化实参 > 环境变量 > 配置文件 > 代码默认值。
配置文件由 `store.load_file_config()` 合并用户级与项目级，项目级覆盖用户级。
字典字段（`models` / `role_models`）跨来源深合并，同名键以高优先级为准。
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import Field, SecretStr
from pydantic.fields import FieldInfo
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict

from .models import CustomProvider, ProviderName
from .store import load_file_config


class FileConfigSource(PydanticBaseSettingsSource):
    """把 `~/.gaca/config.json` 与 `.gaca/config.json` 作为一层配置来源。"""

    def get_field_value(
        self, field: FieldInfo, field_name: str
    ) -> tuple[Any, str, bool]:
        # 取值在 `__call__` 中一次性完成，逐字段接口不使用。
        return None, field_name, False

    def __call__(self) -> dict[str, Any]:
        return load_file_config()


class Settings(BaseSettings):
    """运行配置。字段名转成大写下划线即环境变量名（前缀 `GAI_`）。"""

    model_config = SettingsConfigDict(
        env_prefix="GAI_",
        extra="ignore",
        case_sensitive=False,
    )

    provider: ProviderName = Field(
        default="openai",
        description="默认 provider；各模型调用可单独指定。",
    )
    model: str | None = Field(
        default=None,
        description="默认模型名，按 provider 的命名；未配置时报错而不猜测。",
    )
    models: dict[str, str] = Field(
        default_factory=dict,
        description="模型别名表：别名 → provider:model（或仅 model），环境变量写单行 JSON。",
    )
    role_models: dict[str, str] = Field(
        default_factory=dict,
        description="按角色分配的模型：role → 别名或 provider:model；未配置的角色回落默认。",
    )
    providers: dict[str, CustomProvider] = Field(
        default_factory=dict,
        description="自定义模型源：名称 → 协议/地址/凭证，环境变量写单行 JSON。",
    )

    anthropic_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None
    openai_base_url: str | None = None
    deepseek_api_key: SecretStr | None = None
    # OpenAI 兼容协议的官方端点；留空则用 SDK 默认
    deepseek_base_url: str | None = "https://api.deepseek.com/v1"

    session_db: Path = Field(
        default=Path("workspace/sessions.db"),
        description=(
            "会话库：checkpointer 与 gaca_sessions 元数据共用；相对路径按进程当前目录解析，"
            "`:memory:` 走内存库。"
        ),
    )
    workspace_dir: Path = Field(
        default=Path("workspace"),
        description=(
            "智能体文件工作区根目录；相对路径按进程当前目录解析，启动时自动创建。"
            "会话库落在工作区内时对智能体禁用读写。"
        ),
    )

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        # 返回顺序即优先级：靠前覆盖靠后。
        # 环境变量最高，便于 CI / 临时覆盖；日常配置走配置文件。
        return (
            init_settings,
            env_settings,
            FileConfigSource(settings_cls),
            file_secret_settings,
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """进程内单例；改环境变量或配置文件后需 `get_settings.cache_clear()`。"""
    return Settings()
