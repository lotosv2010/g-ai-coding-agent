"""配置向导：首次完整配置，已配置时进入编辑模式只改选中项。

写入用户级 `~/.gaca/config.json`（权限收紧到 0600）。密钥以明文落盘，
输入阶段不回显；敏感场景后续可替换为系统 keyring。

菜单一律走 `select()` 的上下键选择；只有「其他（手动输入）」落到文本输入。
"""

from __future__ import annotations

import re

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
from g_ai_coding_agent.config.defaults import DEEPSEEK_BASE_URL

from .mcp import with_mcp_servers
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

#: 知识库别名的分隔符，与模型名同一习惯。
RAG_ALIAS_SEPARATOR = MODEL_NAME_SEPARATOR

#: 选填项里表示「清空已保存值」的输入。
CLEAR_VALUE = "-"

#: 支持自定义地址的 provider；anthropic 固定官方地址。
BASE_URL_PROVIDERS = {"openai", "deepseek"}

DEFAULT_BASE_URL = {"deepseek": DEEPSEEK_BASE_URL}

#: 编辑模式菜单项（固定顺序）。
_EDIT_FIELDS = ("provider", "base_url", "api_key", "model", "debug", "mcp", "rag")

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
    """完整向导：模型源 → 地址 → 凭证 → 模型 → MCP 开关 → 知识库。"""
    cfg = _apply_provider(existing, _choose_provider(existing.provider))
    return _edit_rag(_edit_mcp(cfg))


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
            "第三方 MCP 服务的开关；增删改用 gaca mcp 命令",
        ),
        Choice(
            f"知识库：{'开' if cfg.rag_enabled else '关'} · "
            f"{len(cfg.rag_knowledge_bases or {})} 个别名",
            "百炼托管知识库检索（kb_search / kb_list），在这里填检索凭证",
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


def _edit_mcp(cfg: GacaConfig) -> GacaConfig:
    """只保留启用开关；服务增减交给 `gaca mcp`。"""
    if not cfg.mcp_servers:
        print_info("还没有配置 MCP 服务；用 `gaca mcp add <名称> <命令或地址>` 添加。")
        return cfg
    enabled = Confirm.ask("启用 MCP 工具？", default=bool(cfg.mcp_enabled))
    print_info("增删改服务用 `gaca mcp add` / `gaca mcp list` / `gaca mcp remove`。")
    return with_mcp_servers(cfg, dict(cfg.mcp_servers), enable=enabled)


def _ask_required(label: str, current: str | None) -> str:
    """普通必填项：默认值显示在输入框里，回车沿用。"""
    while True:
        answer = (Prompt.ask(label, default=current or None) or "").strip() or (current or "")
        if answer:
            return answer
        print_error(f"{label}不能为空，请重新输入。")


def _ask_secret(label: str, current: str | None) -> str:
    """密钥类必填项：不回显、不用默认值，回车沿用已保存的值。"""
    prompt = f"{label}（回车沿用已保存的值）" if current else f"{label}（必填）"
    while True:
        answer = (Prompt.ask(prompt, password=True) or "").strip() or (current or "")
        if answer:
            return answer
        print_error(f"{label}不能为空，请重新输入。")


def _ask_optional(label: str, current: str | None, *, secret: bool = False) -> str | None:
    """选填项：回车沿用已保存的值，输入 `-` 清空。"""
    prompt = f"{label}（选填，回车沿用，输入 {CLEAR_VALUE} 清空）"
    answer = (Prompt.ask(prompt, password=secret) or "").strip()
    if answer == CLEAR_VALUE:
        return None
    return answer or current


def _parse_rag_aliases(text: str) -> dict[str, str] | None:
    """把 `别名=pipeline_id` 串成字典；格式不对返回 `None`，由调用方重问。"""
    pairs: dict[str, str] = {}
    for item in RAG_ALIAS_SEPARATOR.split(text):
        if not item:
            continue
        alias, sep, pipeline_id = item.partition("=")
        alias, pipeline_id = alias.strip(), pipeline_id.strip()
        if not sep or not alias or not pipeline_id:
            return None
        pairs[alias] = pipeline_id
    return pairs


def _ask_rag_aliases(current: dict[str, str]) -> dict[str, str]:
    """知识库别名表；留空保持原值，`-` 清空。"""
    hint = "、".join(f"{alias}={pipeline_id}" for alias, pipeline_id in current.items())
    label = "知识库别名（`别名=知识库ID`，多个用逗号分隔）"
    if hint:
        label += f"，当前：{hint}"
    while True:
        answer = Prompt.ask(f"{label}；回车沿用，输入 {CLEAR_VALUE} 清空", default=None)
        answer = (answer or "").strip()
        if not answer:
            return current
        if answer == CLEAR_VALUE:
            return {}
        parsed = _parse_rag_aliases(answer)
        if parsed is not None:
            return parsed
        print_error("格式应为 `别名=知识库ID`，多个用逗号分隔，请重新输入。")


def _edit_rag(cfg: GacaConfig) -> GacaConfig:
    """知识库：开关 + 检索凭证；关掉时保留已填的值，方便下次直接开启。"""
    console.print()
    enabled = Confirm.ask("启用企业知识库检索（百炼 RAG）？", default=bool(cfg.rag_enabled))
    data = cfg.model_dump(exclude_none=True)
    data["rag_enabled"] = enabled
    if not enabled:
        return GacaConfig.model_validate(data)

    print_info(
        "检索服务 ID 在百炼控制台「知识库 → 检索服务」里，形如 aid-xxxxxxxxxxxxxxxx，"
        "不是知识库 ID。"
    )
    data["rag_api_key"] = _ask_secret("百炼 API Key", cfg.rag_api_key)
    data["rag_workspace_id"] = _ask_required("业务空间 ID", cfg.rag_workspace_id)
    data["rag_agent_id"] = _ask_required("知识检索服务 ID（aid-…）", cfg.rag_agent_id)
    data["rag_knowledge_bases"] = _ask_rag_aliases(dict(cfg.rag_knowledge_bases or {}))
    data["rag_access_key_id"] = _ask_optional(
        "百炼 OpenAPI AccessKey ID（上传文档/重建索引才需要，检索不用）",
        cfg.rag_access_key_id,
    )
    data["rag_access_key_secret"] = _ask_optional(
        "百炼 OpenAPI AccessKey Secret",
        cfg.rag_access_key_secret,
        secret=True,
    )
    data["rag_category_id"] = _ask_optional(
        "文档类目 ID（上传文档用，检索不用）",
        cfg.rag_category_id,
    )
    print_info("检索工具经本地 MCP 服务 rag 提供：每个会话会拉起一个 Python 子进程。")
    return GacaConfig.model_validate(data)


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
        elif action == "rag":
            cfg = _edit_rag(cfg)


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
    console.print(
        f"  知识库    {'开' if cfg.rag_enabled else '关'} · "
        f"{cfg.rag_workspace_id or '未配置业务空间'}"
    )


def _has_config(cfg: GacaConfig) -> bool:
    """任一项已填写即视为「已配置」，进入编辑模式。"""
    if cfg.model or cfg.models or cfg.providers:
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
