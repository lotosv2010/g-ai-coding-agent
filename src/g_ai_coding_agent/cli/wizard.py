"""配置向导：首次完整配置，已配置时进入编辑模式只改选中项。

写入用户级 `~/.gaca/config.json`（权限收紧到 0600）。密钥以明文落盘，
输入阶段不回显；敏感场景后续可替换为系统 keyring。

菜单一律走 `select()` 的上下键选择；只有「其他（手动输入）」落到文本输入。
"""

from __future__ import annotations

import json
import re
from typing import Any

from rich.prompt import Confirm, Prompt

from g_ai_coding_agent.config import (
    BUILTIN_PROVIDERS,
    ConfigError,
    ConfigScope,
    GacaConfig,
    ProviderName,
    load_scope_config,
    save_config,
    user_config_path,
)
from g_ai_coding_agent.mcps import check_mcp_server

from .render import console, print_error, print_info
from .select import Choice, select

PROVIDER_DESCRIPTIONS: dict[ProviderName, str] = {
    "deepseek": "DeepSeek 官方 API",
    "openai": "OpenAI 官方 API",
    "anthropic": "Anthropic 官方 API",
}

#: 各模型源的常用模型；「其他」允许输入不在列表中的模型名。
PRESET_MODELS: dict[ProviderName, list[str]] = {
    "deepseek": ["deepseek-flash", "deepseek-pro"],
    "openai": ["gpt-4o", "gpt-4o-mini", "gpt-4.1", "o3"],
    "anthropic": ["claude-sonnet-5-5", "claude-opus-5-5", "claude-haiku-5-5"],
}

OTHER_LABEL = "其他（手动输入）"

#: 与 `CustomProvider.protocol` 对应；菜单下标 → 协议名。
PROTOCOLS: tuple[str, ...] = ("openai", "anthropic")

PROTOCOL_DESCRIPTIONS: dict[str, str] = {
    "openai": "OpenAI 兼容协议（多数第三方网关）",
    "anthropic": "Anthropic 兼容协议",
}

#: 自定义模型源名：小写字母/数字开头，允许下划线、点、连字符；不能含 `:`。
PROVIDER_NAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_.-]*$")

#: 手动输入模型时的分隔符：半角/全角逗号、顿号、空白。
MODEL_NAME_SEPARATOR = re.compile(r"[,，、\s]+")

#: 支持自定义地址的 provider；anthropic 固定官方地址。
BASE_URL_PROVIDERS = {"openai", "deepseek"}

DEFAULT_BASE_URL = {"deepseek": "https://api.deepseek.com/v1"}

#: 编辑模式菜单项（固定顺序）。
_EDIT_FIELDS = ("provider", "base_url", "api_key", "model", "debug", "mcp")

#: MCP 服务名：字母/数字开头，允许下划线、点、连字符；与工具名前缀直接拼接。
_MCP_NAME_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]*$")
_EDIT_DONE = "done"
_EDIT_RESET = "reset"


class WizardCancelled(Exception):
    """用户在菜单里按 Esc / Ctrl+C 取消配置。"""


class _ResetRequested(Exception):
    """编辑模式中选择「重新配置全部」。"""


def provider_menu(current: ProviderName | None = None) -> list[Choice]:
    """模型源菜单：当前自定义源置顶，随后是全部内置项与「其他」。"""
    menu: list[Choice] = []
    if current and current not in BUILTIN_PROVIDERS:
        menu.append(Choice(current, "当前自定义模型源"))
    menu.extend(Choice(name, PROVIDER_DESCRIPTIONS[name]) for name in BUILTIN_PROVIDERS)
    menu.append(Choice(OTHER_LABEL, "OpenAI / Anthropic 兼容服务"))
    return menu


def model_menu(provider: ProviderName) -> list[Choice]:
    """模型菜单：预设项 + 「其他」；无预设时返回空表，由调用方直接转文本输入。"""
    presets = PRESET_MODELS.get(provider, [])
    if not presets:
        return []
    return [Choice(name) for name in presets] + [Choice(OTHER_LABEL, "输入列表之外的模型名")]


def _parse_models(text: str) -> list[str]:
    """把「多个用逗号分隔」的输入拆成模型名列表，按出现顺序去重。"""
    return list(dict.fromkeys(name for name in MODEL_NAME_SEPARATOR.split(text) if name))


def _pick_default_model(names: list[str], preferred: str | None = None) -> str:
    """多个模型时让用户选默认模型；只有一个则直接返回。"""
    if len(names) == 1:
        return names[0]
    default = names.index(preferred) if preferred in names else 0
    index = select("选择默认模型", [Choice(name) for name in names], default=default)
    if index is None:
        raise WizardCancelled
    return names[index]


def _ask_models(provider: ProviderName, preferred: str | None = None) -> tuple[list[str], str]:
    """「其他」分支：手动输入一个或多个模型名，空值则重问；多个时再选默认。"""
    while True:
        answer = Prompt.ask(f"请输入 {provider} 的模型名（多个用逗号分隔）").strip()
        names = _parse_models(answer)
        if names:
            return names, _pick_default_model(names, preferred)
        print_error("模型名不能为空，请输入后重试。")


def _choose_provider(current: ProviderName) -> ProviderName:
    """选择模型源；当前自定义源作为首项，避免编辑时被重置为内置默认项。"""
    custom_current = current not in BUILTIN_PROVIDERS
    menu = provider_menu(current)
    offset = 1 if custom_current else 0
    if custom_current:
        default = 0
    else:
        default = BUILTIN_PROVIDERS.index(current) if current in BUILTIN_PROVIDERS else 0

    index = select("选择模型源", menu, default=default)
    if index is None:
        raise WizardCancelled
    if custom_current and index == 0:
        return current
    position = index - offset
    if 0 <= position < len(BUILTIN_PROVIDERS):
        return BUILTIN_PROVIDERS[position]
    return _ask_provider_name()


def _ask_provider_name() -> str:
    """「其他」分支：手动输入模型源名，空值或与内置重名则重问。"""
    while True:
        answer = Prompt.ask("请输入模型源名称（如 dashscope / moonshot）").strip().lower()
        if not answer:
            print_error("模型源名称不能为空，请输入后重试。")
            continue
        if not PROVIDER_NAME_PATTERN.fullmatch(answer):
            print_error("只能包含小写字母、数字、下划线、点或连字符，且不能含冒号。")
            continue
        if answer in BUILTIN_PROVIDERS:
            print_error(f"{answer} 是内置模型源，请直接在上一个菜单中选择。")
            continue
        return answer


def _choose_protocol(default: str) -> str:
    """自定义模型源需要选兼容协议；默认沿用上次配置。"""
    menu = [Choice(name, PROTOCOL_DESCRIPTIONS[name]) for name in PROTOCOLS]
    index = select(
        "选择兼容协议", menu, default=PROTOCOLS.index(default) if default in PROTOCOLS else 0
    )
    if index is None:
        raise WizardCancelled
    return PROTOCOLS[index]


def _ask_api_key(provider: ProviderName, existing_key: str | None) -> str:
    """API Key 必填；已有值时回车沿用（不把旧值作为 default，避免回显）。"""
    prompt = f"{provider} 的 API Key"
    if existing_key:
        prompt += "（回车沿用已保存的值）"
    while True:
        api_key = (Prompt.ask(prompt, password=True) or "").strip() or existing_key
        if api_key:
            return api_key
        print_error("API Key 必填，请重新输入。")


def _ask_required_url(current: str | None) -> str:
    """自定义模型源的地址必填。"""
    while True:
        answer = (Prompt.ask("API 地址（必填）", default=current or None) or "").strip()
        if answer:
            return answer
        print_error("API 地址必填，请输入后重试。")


def _choose_model(provider: ProviderName, existing: GacaConfig) -> tuple[list[str], str]:
    """返回（写入别名表的模型列表，默认模型）。"""
    menu = model_menu(provider)
    if not menu:
        return _ask_models(provider, existing.model)

    presets = PRESET_MODELS[provider]
    default = presets.index(existing.model) if existing.model in presets else 0
    index = select(f"选择默认模型（{provider}）", menu, default=default)
    if index is None:
        raise WizardCancelled
    if index < len(presets):
        return [presets[index]], presets[index]
    return _ask_models(provider, existing.model)


def _provider_api_key(cfg: GacaConfig, provider: ProviderName) -> str | None:
    if provider in BUILTIN_PROVIDERS:
        return getattr(cfg, f"{provider}_api_key")
    custom = cfg.providers.get(provider)
    return custom.api_key if custom else None


def _provider_base_url(cfg: GacaConfig, provider: ProviderName) -> str | None:
    if provider in BUILTIN_PROVIDERS:
        return getattr(cfg, f"{provider}_base_url") or DEFAULT_BASE_URL.get(provider)
    custom = cfg.providers.get(provider)
    return custom.base_url if custom else None


def _with_custom(cfg: GacaConfig, provider: ProviderName, **changes: str | None) -> GacaConfig:
    """更新自定义模型源的某个字段，其余字段原样保留。"""
    data = cfg.model_dump(exclude_none=True)
    providers = dict(data.get("providers") or {})
    entry = dict(providers.get(provider) or {})
    entry.update({key: value for key, value in changes.items() if value is not None})
    providers[provider] = entry
    data["providers"] = providers
    return GacaConfig.model_validate(data)


def _with_model(cfg: GacaConfig, names: list[str], default_model: str) -> GacaConfig:
    """选中模型并入别名表，已有别名不丢。"""
    mapping = dict(cfg.models)
    for name in names:
        mapping.setdefault(name, name)
    data = cfg.model_dump(exclude_none=True)
    data.update({"model": default_model, "models": mapping})
    return GacaConfig.model_validate(data)


def _apply_provider(cfg: GacaConfig, provider: ProviderName) -> GacaConfig:
    """按模型源补齐地址、凭证与模型；未涉及的其他模型源配置保持不变。"""
    is_custom = provider not in BUILTIN_PROVIDERS
    custom = cfg.providers.get(provider) if is_custom else None

    if is_custom:
        protocol = _choose_protocol(custom.protocol if custom else "openai")
        base_url = _ask_required_url(custom.base_url if custom else None)
        api_key = _ask_api_key(provider, custom.api_key if custom else None)
        data = cfg.model_dump(exclude_none=True)
        providers = dict(data.get("providers") or {})
        providers[provider] = {"protocol": protocol, "base_url": base_url, "api_key": api_key}
        data["providers"] = providers
        cfg = GacaConfig.model_validate(data)
    else:
        if provider in BASE_URL_PROVIDERS:
            field = f"{provider}_base_url"
            current = getattr(cfg, field) or DEFAULT_BASE_URL.get(provider) or ""
            answer = Prompt.ask("API 地址（留空使用默认）", default=current or None)
            base_url = (answer or "").strip() or None
            data = cfg.model_dump(exclude_none=True)
            data[field] = base_url
            cfg = GacaConfig.model_validate(data)
        api_key = _ask_api_key(provider, getattr(cfg, f"{provider}_api_key"))
        data = cfg.model_dump(exclude_none=True)
        data[f"{provider}_api_key"] = api_key
        cfg = GacaConfig.model_validate(data)

    names, model_name = _choose_model(provider, cfg)
    data = cfg.model_dump(exclude_none=True)
    data["provider"] = provider
    return _with_model(GacaConfig.model_validate(data), names, model_name)


def _full_flow(existing: GacaConfig) -> GacaConfig:
    """完整向导：模型源 → 地址 → 凭证 → 模型 → MCP 工具。"""
    cfg = _apply_provider(existing, _choose_provider(existing.provider))
    return _edit_mcp(cfg)


def _mask_key(key: str | None) -> str:
    if not key:
        return "未设置"
    return key[:4] + "…" if len(key) > 4 else "****"


def _base_url_label(cfg: GacaConfig) -> str:
    provider = cfg.provider
    if provider in BUILTIN_PROVIDERS and provider not in BASE_URL_PROVIDERS:
        return "官方地址（不可改）"
    return _provider_base_url(cfg, provider) or "默认"


def _edit_menu(cfg: GacaConfig) -> list[Choice]:
    return [
        Choice(f"模型源：{cfg.provider}", "切换后需重新确认地址与凭证"),
        Choice(f"API 地址：{_base_url_label(cfg)}"),
        Choice(f"API Key：{_mask_key(_provider_api_key(cfg, cfg.provider))}"),
        Choice(f"默认模型：{cfg.model or '未设置'}"),
        Choice(
            f"调试模式：{'开' if cfg.debug else '关'}",
            "打印智能体每步原始状态，改后需重启会话",
        ),
        Choice(
            f"MCP 工具：{'开' if cfg.mcp_enabled else '关'} · {len(cfg.mcp_servers or {})} 个服务",
            "第三方 MCP 服务，配置后可让智能体调用其工具",
        ),
        Choice("完成并保存", "写入配置文件"),
        Choice("重新配置全部", "丢弃当前值，从零开始"),
    ]


def _edit_base_url(cfg: GacaConfig) -> GacaConfig:
    provider = cfg.provider
    if provider in BUILTIN_PROVIDERS:
        if provider not in BASE_URL_PROVIDERS:
            print_info(f"{provider} 使用官方地址，无需配置。")
            return cfg
        field = f"{provider}_base_url"
        current = getattr(cfg, field) or DEFAULT_BASE_URL.get(provider) or ""
        answer = Prompt.ask("API 地址（留空使用默认）", default=current or None)
        data = cfg.model_dump(exclude_none=True)
        data[field] = (answer or "").strip() or None
        return GacaConfig.model_validate(data)
    return _with_custom(cfg, provider, base_url=_ask_required_url(_provider_base_url(cfg, provider)))


def _edit_api_key(cfg: GacaConfig) -> GacaConfig:
    provider = cfg.provider
    api_key = _ask_api_key(provider, _provider_api_key(cfg, provider))
    if provider not in BUILTIN_PROVIDERS:
        return _with_custom(cfg, provider, api_key=api_key)
    data = cfg.model_dump(exclude_none=True)
    data[f"{provider}_api_key"] = api_key
    return GacaConfig.model_validate(data)


def _edit_model(cfg: GacaConfig) -> GacaConfig:
    names, model_name = _choose_model(cfg.provider, cfg)
    return _with_model(cfg, names, model_name)


def _edit_debug(cfg: GacaConfig) -> GacaConfig:
    enabled = Confirm.ask("启用调试模式？", default=bool(cfg.debug))
    data = cfg.model_dump(exclude_none=True)
    data["debug"] = enabled
    return GacaConfig.model_validate(data)


def _with_mcp_servers(
    cfg: GacaConfig, servers: dict[str, Any], *, enable: bool | None = None
) -> GacaConfig:
    """写回 MCP 服务表；`enable` 非空时同时改启用开关。"""
    data = cfg.model_dump(exclude_none=True)
    data["mcp_servers"] = servers
    if enable is not None:
        data["mcp_enabled"] = enable
    return GacaConfig.model_validate(data)


def _parse_pairs(text: str) -> dict[str, str]:
    """把 `K=V,K2=V2` 解析成字典；缺 `=` 或空键的片段忽略。"""
    pairs: dict[str, str] = {}
    for chunk in re.split(r"[,，、]+", text or ""):
        key, sep, value = chunk.partition("=")
        key, value = key.strip(), value.strip()
        if sep and key:
            pairs[key] = value
    return pairs


def _format_pairs(pairs: Any) -> str:
    """`K=V` 形式的输入默认值；非字典返回空串。"""
    if not isinstance(pairs, dict):
        return ""
    return ",".join(f"{key}={value}" for key, value in pairs.items())


def _ask_mcp_name(cfg: GacaConfig) -> str:
    servers = cfg.mcp_servers or {}
    while True:
        name = (Prompt.ask("MCP 服务名（如 playwright / filesystem）") or "").strip()
        if not name:
            print_error("服务名不能为空，请输入后重试。")
            continue
        if not _MCP_NAME_PATTERN.fullmatch(name):
            print_error("只能包含字母、数字、下划线、点或连字符，且以字母或数字开头。")
            continue
        if name in servers:
            print_error(f"服务 {name} 已存在，请换一个名字，或改用「编辑服务」。")
            continue
        return name


def _ask_stdio_server(name: str, current: dict[str, Any]) -> dict[str, Any]:
    """引导填写本地进程配置；校验不过则带着已填值重来。"""
    while True:
        raw_args = current.get("args") or []
        if isinstance(raw_args, str):
            raw_args = raw_args.split()
        server: dict[str, Any] = {
            "command": (
                Prompt.ask("启动命令（如 npx）", default=current.get("command") or None) or ""
            ).strip()
        }
        args = (Prompt.ask("参数（空格分隔，可留空）", default=" ".join(raw_args)) or "").strip()
        if args:
            server["args"] = args.split()
        env = Prompt.ask(
            "环境变量（K=V，逗号分隔，可留空）", default=_format_pairs(current.get("env"))
        )
        if _parse_pairs(env):
            server["env"] = _parse_pairs(env)
        cwd = (Prompt.ask("工作目录（可留空）", default=str(current.get("cwd") or "")) or "").strip()
        if cwd:
            server["cwd"] = cwd
        error = check_mcp_server(name, server)
        if error is None:
            return server
        print_error(f"{error}\n请重新填写。")


def _ask_remote_server(name: str, current: dict[str, Any]) -> dict[str, Any]:
    """引导填写远程服务配置；校验不过则带着已填值重来。"""
    while True:
        server: dict[str, Any] = {
            "url": (
                Prompt.ask("服务地址（如 https://host/mcp）", default=current.get("url") or None)
                or ""
            ).strip()
        }
        headers = Prompt.ask(
            "请求头（K=V，逗号分隔，可留空）", default=_format_pairs(current.get("headers"))
        )
        if _parse_pairs(headers):
            server["headers"] = _parse_pairs(headers)
        error = check_mcp_server(name, server)
        if error is None:
            return server
        print_error(f"{error}\n请重新填写。")


def _ask_mcp_server(name: str, current: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """选择连接方式后引导填写；返回 None 表示放弃。"""
    current = dict(current or {})
    menu = [
        Choice("本地进程（stdio）", "用 command + args 拉起本地 MCP 服务"),
        Choice("远程服务（remote）", "用 url 连接已部署的 MCP 服务"),
    ]
    index = select("连接方式", menu, default=1 if current.get("url") else 0)
    if index is None:
        return None
    if index == 1:
        return _ask_remote_server(name, current)
    return _ask_stdio_server(name, current)


def _choose_mcp_server(title: str, servers: dict[str, Any]) -> str | None:
    """让用户选一个服务，返回服务名；Esc 返回 None。"""
    menu = [
        Choice(
            name,
            "远程服务" if isinstance(server, dict) and server.get("url") else "本地进程",
        )
        for name, server in servers.items()
    ]
    index = select(title, menu)
    return None if index is None else list(servers)[index]


def _mcp_menu(cfg: GacaConfig) -> list[Choice]:
    count = len(cfg.mcp_servers or {})
    return [
        Choice(f"MCP 工具：{'开' if cfg.mcp_enabled else '关'}", "关闭时不拉起任何 MCP 服务"),
        Choice("添加服务", "配置一个本地进程或远程 MCP 服务"),
        Choice(f"编辑服务（{count} 个）"),
        Choice(f"删除服务（{count} 个）"),
        Choice("粘贴 JSON 配置", "从 Claude Desktop 之类的 mcpServers 配置导入"),
        Choice("返回", "回到上一级菜单"),
    ]


def _add_mcp_server(cfg: GacaConfig) -> GacaConfig:
    name = _ask_mcp_name(cfg)
    server = _ask_mcp_server(name)
    if server is None:
        print_info("已放弃添加。")
        return cfg
    servers = dict(cfg.mcp_servers or {})
    servers[name] = server
    if not cfg.mcp_enabled:
        print_info("已自动开启 MCP 工具。")
    return _with_mcp_servers(cfg, servers, enable=True)


def _edit_one_mcp_server(cfg: GacaConfig) -> GacaConfig:
    servers = cfg.mcp_servers or {}
    if not servers:
        print_info("还没有配置任何 MCP 服务。")
        return cfg
    name = _choose_mcp_server("选择要编辑的服务", servers)
    if name is None:
        return cfg
    current = servers[name]
    server = _ask_mcp_server(name, dict(current) if isinstance(current, dict) else None)
    if server is None:
        return cfg
    updated = dict(servers)
    updated[name] = server
    return _with_mcp_servers(cfg, updated)


def _remove_mcp_server(cfg: GacaConfig) -> GacaConfig:
    servers = cfg.mcp_servers or {}
    if not servers:
        print_info("还没有配置任何 MCP 服务。")
        return cfg
    name = _choose_mcp_server("选择要删除的服务", servers)
    if name is None:
        return cfg
    if not Confirm.ask(f"删除 MCP 服务 {name}？", default=False):
        return cfg
    updated = dict(servers)
    updated.pop(name, None)
    return _with_mcp_servers(cfg, updated)


def _paste_mcp_json(cfg: GacaConfig) -> GacaConfig:
    """粘贴 `mcpServers` JSON；空行结束，Ctrl+C 放弃本次粘贴。"""
    console.print("[dim]粘贴 JSON（支持整段或单行，空行结束）：[/]")
    lines: list[str] = []
    try:
        while True:
            line = Prompt.ask("JSON" if not lines else "继续", default="")
            if not line.strip():
                if lines:
                    break
                continue
            lines.append(line)
    except KeyboardInterrupt:
        console.print()
        print_info("已取消粘贴。")
        return cfg
    try:
        payload = json.loads("\n".join(lines))
    except json.JSONDecodeError as exc:
        print_error(f"JSON 解析失败：{exc}")
        return cfg
    if isinstance(payload, dict) and "mcpServers" in payload:
        payload = payload["mcpServers"]
    if not isinstance(payload, dict) or not payload:
        print_error('JSON 需要是 {服务名: 配置} 或 {"mcpServers": {...}} 形式。')
        return cfg

    servers = dict(cfg.mcp_servers or {})
    errors: list[str] = []
    added: list[str] = []
    for name, server in payload.items():
        if not isinstance(name, str) or not _MCP_NAME_PATTERN.fullmatch(name):
            errors.append(f"{name}: 服务名只能包含字母、数字、下划线、点或连字符。")
            continue
        error = check_mcp_server(name, server)
        if error:
            errors.append(error)
            continue
        servers[name] = server
        added.append(name)
    if errors:
        print_error("以下服务未导入：\n" + "\n".join(f"  - {item}" for item in errors))
    if not added:
        return cfg
    print_info(f"已导入 {len(added)} 个服务：{', '.join(added)}")
    return _with_mcp_servers(cfg, servers, enable=True)


def _edit_mcp(cfg: GacaConfig) -> GacaConfig:
    """MCP 子菜单：开关、增删改服务、粘贴 JSON；Esc 只返回上一级。"""
    while True:
        console.print()
        index = select("MCP 工具", _mcp_menu(cfg))
        if index is None:
            return cfg
        if index == 0:
            enabled = Confirm.ask("启用 MCP 工具？", default=bool(cfg.mcp_enabled))
            cfg = _with_mcp_servers(cfg, dict(cfg.mcp_servers or {}), enable=enabled)
        elif index == 1:
            cfg = _add_mcp_server(cfg)
        elif index == 2:
            cfg = _edit_one_mcp_server(cfg)
        elif index == 3:
            cfg = _remove_mcp_server(cfg)
        elif index == 4:
            cfg = _paste_mcp_json(cfg)
        else:
            return cfg


def _edit_flow(existing: GacaConfig) -> GacaConfig | None:
    """编辑菜单：每次只改一项，改完回到菜单，直到「完成并保存」。"""
    cfg = existing
    while True:
        console.print()
        index = select("编辑配置", _edit_menu(cfg), default=len(_EDIT_FIELDS))
        if index is None:
            return None
        action = _EDIT_FIELDS[index] if index < len(_EDIT_FIELDS) else (
            _EDIT_DONE if index == len(_EDIT_FIELDS) else _EDIT_RESET
        )
        if action == _EDIT_DONE:
            return cfg
        if action == _EDIT_RESET:
            raise _ResetRequested
        if action == "provider":
            cfg = _apply_provider(cfg, _choose_provider(cfg.provider))
        elif action == "base_url":
            cfg = _edit_base_url(cfg)
        elif action == "api_key":
            cfg = _edit_api_key(cfg)
        elif action == "model":
            cfg = _edit_model(cfg)
        elif action == "debug":
            cfg = _edit_debug(cfg)
        elif action == "mcp":
            cfg = _edit_mcp(cfg)


def _preview(cfg: GacaConfig) -> None:
    provider = cfg.provider
    custom = cfg.providers.get(provider)
    api_key = custom.api_key if custom else getattr(cfg, f"{provider}_api_key", None)
    base_url = custom.base_url if custom else getattr(cfg, f"{provider}_base_url", None)
    protocol = custom.protocol if custom else None

    console.print()
    console.print(f"  模型源    [bold]{provider}[/]")
    if protocol:
        console.print(f"  协议      {PROTOCOL_DESCRIPTIONS[protocol]}")
    if base_url:
        console.print(f"  地址      {base_url}")
    console.print(f"  API Key   {_mask_key(api_key)}")
    console.print(f"  模型列表  {', '.join(cfg.models)}")
    console.print(f"  默认模型  [bold]{cfg.model}[/]")
    console.print(f"  调试模式  {'开' if cfg.debug else '关'}")
    console.print(
        f"  MCP 工具  {'开' if cfg.mcp_enabled else '关'} · {len(cfg.mcp_servers or {})} 个服务"
    )


def _has_config(cfg: GacaConfig) -> bool:
    """任一项已填写即视为「已配置」，进入编辑模式。"""
    if cfg.model or cfg.models or cfg.providers:
        return True
    if cfg.mcp_enabled or cfg.mcp_servers:
        return True
    return any(getattr(cfg, f"{name}_api_key") for name in BUILTIN_PROVIDERS)


def _cancel() -> None:
    console.print()
    print_info("已取消，未写入任何配置。")


def run_wizard(
    *,
    scope: ConfigScope = "user",
    force_full: bool = False,
) -> GacaConfig | None:
    """已有配置时进入编辑模式；未配置或 `force_full` 时走完整向导。"""
    console.print()
    console.print("[bold cyan]gaca 配置向导[/]")
    console.print("[dim]方向键移动 · 回车确认 · Esc 取消[/]")

    try:
        existing = load_scope_config(scope)
    except ConfigError as exc:
        print_error(f"{exc}\n将从默认值开始配置，保存后会覆盖该文件。")
        existing = GacaConfig()

    try:
        if force_full or not _has_config(existing):
            cfg = _full_flow(existing)
        else:
            try:
                cfg = _edit_flow(existing)
            except _ResetRequested:
                cfg = _full_flow(existing)
            if cfg is None:
                _cancel()
                return None

        _preview(cfg)

        if not Confirm.ask(f"保存到 {user_config_path()}？", default=True):
            _cancel()
            return None
    except (WizardCancelled, EOFError, KeyboardInterrupt):
        _cancel()
        return None

    path = save_config(cfg, scope=scope)
    print_info(f"配置已保存：{path}")
    return cfg
