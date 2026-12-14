"""运行配置：环境变量 `GAI_*` + 配置文件，统一装配成 `Settings`。

优先级（高 → 低）：初始化实参 > 环境变量 > 配置文件 > 代码默认值。
配置文件由 `store.load_file_config()` 合并用户级与项目级，项目级覆盖用户级；
覆盖粒度是**顶层整键**，没有深合并（项目级写 `models` 会整表替换用户级的 `models`）。
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import Field, SecretStr
from pydantic.fields import FieldInfo
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict

from .defaults import (
    DEEPSEEK_BASE_URL,
    DEFAULT_APPROVAL,
    DOCKER_IMAGE,
    EXECUTE_TIMEOUT_SECONDS,
    LIMA_INSTANCE,
    LIMA_WORKDIR,
    RAG_TIMEOUT_SECONDS,
)
from .models import CustomProvider, ProviderName
from .paths import get_project_root
from .store import load_file_config


class FileConfigSource(PydanticBaseSettingsSource):
    """把 `~/.gaca/config.json` 与 `.gaca/config.json` 作为一层配置来源。

    项目级配置跟随 `set_project_root()`，`--workspace` 指向别的目录时读的是那个目录的
    `.gaca/config.json`，而不是进程启动目录。
    """

    def get_field_value(self, field: FieldInfo, field_name: str) -> tuple[Any, str, bool]:
        # 取值在 `__call__` 中一次性完成，逐字段接口不使用。
        return None, field_name, False

    def __call__(self) -> dict[str, Any]:
        return load_file_config(get_project_root())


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
    deepseek_base_url: str | None = DEEPSEEK_BASE_URL

    thinking_budget_tokens: int | None = Field(
        default=None,
        description=(
            "Anthropic 协议模型的扩展思考预算（token），留空不请求思考；"
            "低于 1024 按 1024 处理（GAI_THINKING_BUDGET_TOKENS）。"
        ),
    )

    session_db: Path | None = Field(
        default=None,
        description=(
            "会话库：checkpointer 与 gaca_sessions 元数据共用；缺省落在项目状态目录，"
            "相对路径按项目根解析，`:memory:` 走内存库。"
        ),
    )
    workspace_dir: Path | None = Field(
        default=None,
        description=(
            "智能体文件工作区根目录；缺省为启动目录（智能体新建的项目落在用户当前目录），"
            "相对路径按项目根解析。`--workspace` 优先于本项。"
        ),
    )
    state_dir: Path | None = Field(
        default=None,
        description=(
            "项目状态目录（会话库、项目记忆）；缺省为 `~/.gaca/projects/<项目 key>/`，"
            "相对路径按项目根解析。"
        ),
    )
    memory_enabled: bool = Field(
        default=True,
        description="是否启用两层长期记忆（GAI_MEMORY_ENABLED）。",
    )
    mcp_enabled: bool = Field(
        default=False,
        description=(
            "是否启用第三方 MCP 工具；在 `gaca init` 中开关，写入 "
            "`~/.gaca/config.json`。默认关闭，启用后会拉起所配置的 MCP 服务。"
        ),
    )
    mcp_servers: dict[str, Any] = Field(
        default_factory=dict,
        description=(
            "第三方 MCP 服务表，结构同 Claude Desktop 的 mcpServers；"
            "在 `gaca init` 中添加，保存于 `~/.gaca/config.json`。"
        ),
    )

    rag_enabled: bool = Field(
        default=False,
        description=(
            "是否启用知识库检索工具（GAI_RAG_ENABLED）；默认关闭，"
            "未启用时不发任何请求，也不向模型暴露 kb_search / kb_list。"
        ),
    )
    rag_api_key: SecretStr | None = Field(
        default=None,
        description="百炼 API Key（GAI_RAG_API_KEY），与 provider 凭证同样明文落盘、文件 0600。",
    )
    rag_workspace_id: str | None = Field(
        default=None,
        description="百炼业务空间 ID（GAI_RAG_WORKSPACE_ID），拼检索 endpoint 的子域。",
    )
    rag_agent_id: str | None = Field(
        default=None,
        description=(
            "已发布的知识检索服务实例 ID（GAI_RAG_AGENT_ID，形如 aid-xxxxxxxxxxxxxxxx），"
            "不是知识库 ID。"
        ),
    )
    rag_knowledge_bases: dict[str, str] = Field(
        default_factory=dict,
        description="知识库别名 → pipeline_id（GAI_RAG_KNOWLEDGE_BASES，单行 JSON）。",
    )
    rag_category_id: str | None = Field(
        default=None,
        description=(
            "百炼文档类目 ID（GAI_RAG_CATEGORY_ID）；`gaca kb upload` 上传与登记文档时使用，"
            "检索链路不使用。"
        ),
    )
    rag_access_key_id: str | None = Field(
        default=None,
        description=(
            "百炼 OpenAPI 的 AccessKey ID（GAI_RAG_ACCESS_KEY_ID）；仅为上传文档、"
            "重建索引等管理接口预留，检索链路不使用。"
        ),
    )
    rag_access_key_secret: SecretStr | None = Field(
        default=None,
        description=(
            "百炼 OpenAPI 的 AccessKey Secret（GAI_RAG_ACCESS_KEY_SECRET）；"
            "同样明文落盘、文件 0600。"
        ),
    )
    rag_timeout_seconds: float = Field(
        default=RAG_TIMEOUT_SECONDS,
        description="单次知识库检索的超时秒数（GAI_RAG_TIMEOUT_SECONDS，可带小数）。",
    )

    executor: str = Field(
        default="auto",
        description="命令执行环境：auto / host / wsl / docker / lima / off（GAI_EXECUTOR）。",
    )
    execute_timeout_seconds: int = Field(
        default=EXECUTE_TIMEOUT_SECONDS,
        description="单条命令的默认超时秒数；`execute` 工具可自行覆盖（GAI_EXECUTE_TIMEOUT_SECONDS）。",
    )
    execute_approval: str = Field(
        default=DEFAULT_APPROVAL,
        description=(
            "命令审批策略：dangerous（危险命令才弹）/ always / never（GAI_EXECUTE_APPROVAL）。"
        ),
    )
    wsl_distro: str | None = Field(
        default=None,
        description="WSL 发行版名称；留空用默认发行版（GAI_WSL_DISTRO）。",
    )
    docker_image: str = Field(
        default=DOCKER_IMAGE,
        description="docker 执行器使用的镜像（GAI_DOCKER_IMAGE）。",
    )
    lima_instance: str = Field(
        default=LIMA_INSTANCE,
        description="lima 执行器使用的实例名（GAI_LIMA_INSTANCE）。",
    )
    lima_workdir: str | None = Field(
        default=None,
        description=f"lima 实例内的工作目录；留空用 {LIMA_WORKDIR}（GAI_LIMA_WORKDIR）。",
    )

    debug: bool = Field(
        default=False,
        description="调试模式：langgraph 逐步打印 updates/values 原始状态，会与 REPL 渲染混在一起（GAI_DEBUG）。",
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
