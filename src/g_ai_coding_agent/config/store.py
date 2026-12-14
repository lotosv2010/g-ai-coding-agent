"""配置文件读写：用户级为基准，项目级覆盖；原子写入并收紧权限。"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Literal

from .models import GacaConfig
from .paths import project_config_path, user_config_path

#: 写入范围：用户级 `~/.gaca/config.json` 或项目级 `.gaca/config.json`。
ConfigScope = Literal["user", "project"]

#: 用户粘贴的 MCP 配置是 camelCase（Claude Desktop / Cursor 习惯），模型字段是 snake_case；
#: 只归一化顶层，`mcpServers` 内部的键保持 fastmcp 原样。RAG 的键照同一先例兼容 camelCase。
_KEY_ALIASES: dict[str, str] = {
    "mcpServers": "mcp_servers",
    "mcpEnabled": "mcp_enabled",
    "ragEnabled": "rag_enabled",
    "ragApiKey": "rag_api_key",
    "ragWorkspaceId": "rag_workspace_id",
    "ragAgentId": "rag_agent_id",
    "ragKnowledgeBases": "rag_knowledge_bases",
    "ragCategoryId": "rag_category_id",
    "ragAccessKeyId": "rag_access_key_id",
    "ragAccessKeySecret": "rag_access_key_secret",
    "ragTimeoutSeconds": "rag_timeout_seconds",
}

#: 判断「是否已配置」时，各 provider 对应的凭证字段。
_PROVIDER_KEY_FIELDS: dict[str, str] = {
    "openai": "openai_api_key",
    "deepseek": "deepseek_api_key",
    "anthropic": "anthropic_api_key",
}


class ConfigError(RuntimeError):
    """配置文件无法解析或写入失败。"""


def _read_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ConfigError(f"配置文件无法读取：{path}（{exc}）") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"配置文件顶层必须是 JSON 对象：{path}")
    # 归一化放在两条读路径的唯一公共出口，`load_file_config` 与 `load_scope_config` 都受益。
    return {_KEY_ALIASES.get(key, key): value for key, value in data.items()}


def _scope_path(scope: ConfigScope, cwd: Path | None = None) -> Path:
    return user_config_path() if scope == "user" else project_config_path(cwd)


def load_file_config(cwd: Path | None = None) -> dict[str, Any]:
    """合并用户级与项目级配置，项目级按顶层键覆盖用户级。"""
    merged: dict[str, Any] = {}
    for path in (user_config_path(), project_config_path(cwd)):
        for key, value in _read_json(path).items():
            # `null` 表示「未设置」，不覆盖下层已有的值。
            if value is None:
                continue
            merged[key] = value
    return merged


def load_config(cwd: Path | None = None) -> GacaConfig:
    """按优先级合并后的配置对象；文件不存在时返回默认值。"""
    return GacaConfig.model_validate(load_file_config(cwd))


def load_scope_config(scope: ConfigScope = "user", cwd: Path | None = None) -> GacaConfig:
    """只读单个层级的配置，用于向导回填，避免把项目级的值写进用户级。"""
    return GacaConfig.model_validate(_read_json(_scope_path(scope, cwd)))


def save_config(
    cfg: GacaConfig,
    *,
    scope: ConfigScope = "user",
    cwd: Path | None = None,
) -> Path:
    """写入配置文件并返回路径；`None` 字段不落盘。"""
    path = _scope_path(scope, cwd)
    path.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write(path, cfg.model_dump(mode="json", exclude_none=True))
    return path


def is_configured(*, cwd: Path | None = None) -> bool:
    """默认 provider 已有凭证即视为已配置；否则需要首次向导。"""
    cfg = load_config(cwd)
    if cfg.provider in _PROVIDER_KEY_FIELDS:
        return bool(getattr(cfg, _PROVIDER_KEY_FIELDS[cfg.provider]))
    custom = cfg.providers.get(cfg.provider)
    return bool(custom and custom.api_key)


def _atomic_write(path: Path, payload: dict[str, Any]) -> None:
    """临时文件 + `os.replace` 原子替换，避免写一半留下坏 JSON。"""
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        _restrict_permissions(tmp)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    _restrict_permissions(path)


def _restrict_permissions(path: Path) -> None:
    """POSIX 下收紧到 0600；Windows 上 chmod 只影响只读位，尽力而为。"""
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
