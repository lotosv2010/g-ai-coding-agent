"""模型接入：把配置里的 provider 装配成 LangChain `BaseChatModel`。

上层只依赖 `build_chat_model()`，不 import 具体供应商包（anthropic / openai）。
规格见 `docs/specs/004-model-access.md`。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from pydantic import SecretStr

from g_ai_coding_agent.config import CustomProvider, ProviderName, Settings, get_settings

if TYPE_CHECKING:
    from langchain_core.language_models import BaseChatModel

__all__ = [
    "PROVIDERS",
    "ProviderConfigError",
    "available_models",
    "build_chat_model",
    "build_chat_model_for_role",
    "resolve_model",
]

DEFAULT_ANTHROPIC_MAX_TOKENS = 4096
#: Anthropic 官方端点；显式传入，避免被宿主环境的 ANTHROPIC_BASE_URL 带偏。
_ANTHROPIC_BASE_URL = "https://api.anthropic.com"


class ProviderConfigError(ValueError):
    """provider 配置不完整。消息里只点名配置项，不含密钥值。"""


def _require_secret(value: SecretStr | None, env_name: str) -> SecretStr:
    if value is None or not value.get_secret_value():
        raise ProviderConfigError(
            f"缺少凭证：请运行 `gaca init` 配置，或设置环境变量 {env_name}"
        )
    return value


def _apply_thinking(settings: Settings, kwargs: dict[str, Any]) -> None:
    """给 Anthropic 协议模型开启扩展思考。

    ChatAnthropic 只在显式传 `thinking` 时才请求思考块，不传则模型完全不思考，
    CLI 也就没有内容可显示。API 要求 `budget_tokens >= 1024` 且
    `max_tokens > budget_tokens`，这里一并兜住。
    """
    budget = settings.thinking_budget_tokens
    if not budget or budget <= 0:
        return
    budget = max(1024, budget)
    kwargs.setdefault("thinking", {"type": "enabled", "budget_tokens": budget})
    current = int(kwargs.get("max_tokens") or DEFAULT_ANTHROPIC_MAX_TOKENS)
    kwargs["max_tokens"] = max(current, budget + 1024)


def _build_openai(settings: Settings, model: str, **kwargs: Any) -> BaseChatModel:
    # 供应商 SDK 延迟到真正装配时导入：只加载配置里用到的那一个，
    # 导入 anthropic / openai 各要数秒，启动时全部加载会明显拖慢 CLI。
    from langchain_openai import ChatOpenAI

    # 仅在显式配置 base_url 时传入；传 None 会让 SDK 回退读 OPENAI_BASE_URL。
    if settings.openai_base_url:
        kwargs.setdefault("base_url", settings.openai_base_url)
    return ChatOpenAI(
        model=model,
        api_key=_require_secret(settings.openai_api_key, "GAI_OPENAI_API_KEY"),
        **kwargs,
    )


def _build_deepseek(settings: Settings, model: str, **kwargs: Any) -> BaseChatModel:
    from langchain_openai import ChatOpenAI

    if not settings.deepseek_base_url:
        raise ProviderConfigError(
            "deepseek 缺少网关地址：请运行 `gaca init` 配置，或设置 GAI_DEEPSEEK_BASE_URL"
        )
    return ChatOpenAI(
        model=model,
        base_url=settings.deepseek_base_url,
        api_key=_require_secret(settings.deepseek_api_key, "GAI_DEEPSEEK_API_KEY"),
        **kwargs,
    )


def _build_anthropic(settings: Settings, model: str, **kwargs: Any) -> BaseChatModel:
    from langchain_anthropic import ChatAnthropic

    # 显式传 base_url：ChatAnthropic 会读 ANTHROPIC_BASE_URL 环境变量，
    # 不传的话可能被宿主环境的地址带偏。
    kwargs.setdefault("base_url", _ANTHROPIC_BASE_URL)
    kwargs.setdefault("max_tokens", DEFAULT_ANTHROPIC_MAX_TOKENS)
    _apply_thinking(settings, kwargs)
    # ChatAnthropic 的 __init__ 签名是 (*args, **kwargs)，mypy 认不出 `model`，
    # 这里显式标注：字段别名 model 即构造参数。
    return ChatAnthropic(
        model=model,
        api_key=_require_secret(settings.anthropic_api_key, "GAI_ANTHROPIC_API_KEY"),
        **kwargs,
    )  # type: ignore[call-arg]


#: provider 注册表：名字 → 装配函数，新增内置 provider 只需在这里加一行。
#: 用户自定义模型源走 `_build_custom`，不进这张表。
PROVIDERS: dict[ProviderName, Any] = {
    "openai": _build_openai,
    "deepseek": _build_deepseek,
    "anthropic": _build_anthropic,
}


def _build_custom(settings: Settings, provider: str, model: str, **kwargs: Any) -> BaseChatModel:
    """按 `settings.providers` 里的自定义模型源装配。"""
    custom: CustomProvider | None = settings.providers.get(provider)
    if custom is None:
        known = " / ".join([*PROVIDERS, *settings.providers])
        raise ProviderConfigError(f"未知 provider：{provider!r}（可用：{known}）")
    if not custom.api_key:
        raise ProviderConfigError(
            f"缺少凭证：请运行 `gaca init` 配置 {provider} 的 API Key"
        )
    secret = SecretStr(custom.api_key)
    if custom.protocol == "anthropic":
        from langchain_anthropic import ChatAnthropic

        kwargs.setdefault("base_url", custom.base_url or _ANTHROPIC_BASE_URL)
        kwargs.setdefault("max_tokens", DEFAULT_ANTHROPIC_MAX_TOKENS)
        _apply_thinking(settings, kwargs)
        return ChatAnthropic(model=model, api_key=secret, **kwargs)  # type: ignore[call-arg]
    if not custom.base_url:
        raise ProviderConfigError(
            f"{provider} 缺少服务地址：请运行 `gaca init` 重新配置"
        )
    from langchain_openai import ChatOpenAI

    return ChatOpenAI(model=model, base_url=custom.base_url, api_key=secret, **kwargs)


def resolve_model(
    name: str | None = None,
    *,
    settings: Settings | None = None,
) -> tuple[ProviderName, str]:
    """把 `provider:model`、单模型名、别名或 `None` 解析成 `(provider, model)`。

    - ``None`` / ``""`` → 用默认 provider 与 `GAI_MODEL`
    - ``"deepseek-chat"`` → 默认 provider + 该模型
    - ``"openai:gpt-5"`` → 指定 provider
    - ``"gold"`` → 先查 `GAI_MODELS` 别名表，命中则按别名值（只展开一层）继续解析
    """
    settings = settings or get_settings()
    provider: ProviderName = settings.provider
    model = settings.model

    if name:
        name = settings.models.get(name, name)
        head, sep, tail = name.partition(":")
        if sep:
            if head not in PROVIDERS and head not in settings.providers:
                known = " / ".join([*PROVIDERS, *settings.providers])
                raise ProviderConfigError(f"未知 provider：{head!r}（可用：{known}）")
            provider = head
            model = tail
        else:
            model = name

    if not model:
        raise ProviderConfigError(
            f"provider {provider!r} 没有可用模型名：请运行 `gaca init` 配置，或设置 GAI_MODEL"
        )
    return provider, model


def build_chat_model(
    name: str | None = None,
    *,
    settings: Settings | None = None,
    **kwargs: Any,
) -> BaseChatModel:
    """按 provider 注册表装配聊天模型。

    额外关键字参数（`temperature` / `max_tokens` / `timeout` 等）原样透传给底层
    供应商实现，便于上层按场景覆盖默认值。
    """
    settings = settings or get_settings()
    provider, model = resolve_model(name, settings=settings)
    build = PROVIDERS.get(provider)
    if build is None:
        return _build_custom(settings, provider, model, **kwargs)
    return build(settings, model, **kwargs)


def build_chat_model_for_role(
    role: str,
    *,
    settings: Settings | None = None,
    **kwargs: Any,
) -> BaseChatModel:
    """按角色装配模型；`GAI_ROLE_MODELS` 未配置该角色时回落默认 provider/model。

    角色值可以是别名或 `provider:model`，解析规则与 `build_chat_model` 一致。
    """
    settings = settings or get_settings()
    return build_chat_model(settings.role_models.get(role), settings=settings, **kwargs)


def available_models(*, settings: Settings | None = None) -> dict[str, str]:
    """返回别名表副本，供会话内 `/model` 列表展示；改副本不影响配置。"""
    return dict((settings or get_settings()).models)

