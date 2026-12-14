"""落盘配置模型：`~/.gaca/config.json` 与 `.gaca/config.json` 的结构。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from .defaults import DEEPSEEK_BASE_URL

#: 内置模型源；顺序即向导菜单顺序。
BUILTIN_PROVIDERS: tuple[str, ...] = ("deepseek", "openai", "anthropic")

#: 模型源名；内置名与用户手动输入的自定义名共用同一命名空间。
ProviderName = str


class CustomProvider(BaseModel):
    """用户手动输入的模型源：兼容协议 + 地址 + 凭证。"""

    model_config = ConfigDict(extra="ignore")

    protocol: Literal["openai", "anthropic"] = Field(
        default="openai",
        description="兼容协议：openai 走 ChatOpenAI，anthropic 走 ChatAnthropic。",
    )
    base_url: str | None = Field(default=None, description="服务地址。")
    api_key: str | None = Field(default=None, description="API Key（明文落盘，文件权限 0600）。")


class GacaConfig(BaseModel):
    """配置文件内容；字段名与 `Settings` 一一对应，便于直接回填。"""

    model_config = ConfigDict(extra="ignore")

    provider: ProviderName = Field(default="openai", description="模型源，首次配置默认 openai。")
    model: str | None = Field(default=None, description="默认模型名。")
    models: dict[str, str] = Field(
        default_factory=dict,
        description="模型列表：别名 → provider:model（或裸模型名）。",
    )
    role_models: dict[str, str] = Field(
        default_factory=dict,
        description="按角色分配的模型；未配置的角色回落默认。",
    )

    providers: dict[str, CustomProvider] = Field(
        default_factory=dict,
        description="自定义模型源：名称 → 协议/地址/凭证；内置模型源不写在这里。",
    )

    openai_api_key: str | None = None
    openai_base_url: str | None = None
    anthropic_api_key: str | None = None
    deepseek_api_key: str | None = None
    deepseek_base_url: str | None = DEEPSEEK_BASE_URL

    thinking_budget_tokens: int | None = Field(
        default=None,
        description="Anthropic 协议模型的扩展思考预算；None 表示不请求思考。",
    )

    session_db: Path | None = Field(default=None, description="会话库路径；缺省落在项目状态目录。")
    workspace_dir: Path | None = Field(
        default=None, description="智能体工作区根目录；缺省为启动目录。"
    )
    state_dir: Path | None = Field(
        default=None, description="项目状态目录；缺省为 `~/.gaca/projects/<项目 key>/`。"
    )
    memory_enabled: bool | None = Field(
        default=None,
        description="是否启用两层长期记忆；None 表示未设置，回落默认值。",
    )
    mcp_enabled: bool | None = Field(
        default=None,
        description="是否启用第三方 MCP 工具；None 表示未设置，回落默认关闭。",
    )
    mcp_servers: dict[str, Any] | None = Field(
        default=None,
        description="第三方 MCP 服务表；结构同 Claude Desktop 的 mcpServers。",
    )

    rag_enabled: bool | None = Field(
        default=None,
        description="是否启用知识库检索工具；None 表示未设置，回落默认关闭。",
    )
    rag_api_key: str | None = Field(
        default=None,
        description="百炼 API Key（明文落盘，文件权限 0600）。",
    )
    rag_workspace_id: str | None = Field(
        default=None, description="百炼业务空间 ID，拼检索 endpoint 的子域。"
    )
    rag_agent_id: str | None = Field(
        default=None, description="已发布的知识检索服务实例 ID（aid-…）。"
    )
    rag_knowledge_bases: dict[str, str] | None = Field(
        default=None, description="知识库别名 → pipeline_id。"
    )
    rag_category_id: str | None = Field(
        default=None, description="百炼文档类目 ID；上传文档、登记文档时需要。"
    )
    rag_access_key_id: str | None = Field(
        default=None,
        description="百炼 OpenAPI AccessKey ID；仅上传文档、重建索引等管理接口使用。",
    )
    rag_access_key_secret: str | None = Field(
        default=None,
        description="百炼 OpenAPI AccessKey Secret（明文落盘，文件权限 0600）。",
    )
    rag_timeout_seconds: float | None = Field(
        default=None, description="单次知识库检索的超时秒数，可带小数。"
    )
    debug: bool | None = Field(
        default=None,
        description="调试模式：langgraph 打印每步原始 updates/values；None 表示未设置。",
    )

    executor: str | None = Field(
        default=None, description="命令执行环境：auto / host / wsl / docker / lima / off。"
    )
    execute_timeout_seconds: int | None = Field(
        default=None, description="单条命令的默认超时秒数。"
    )
    execute_approval: str | None = Field(
        default=None, description="命令审批策略：dangerous / always / never。"
    )
    wsl_distro: str | None = Field(default=None, description="WSL 发行版名称。")
    docker_image: str | None = Field(default=None, description="docker 执行器使用的镜像。")
    lima_instance: str | None = Field(default=None, description="lima 执行器使用的实例名。")
    lima_workdir: str | None = Field(
        default=None, description="lima 实例内的工作目录；None 表示用默认值。"
    )
