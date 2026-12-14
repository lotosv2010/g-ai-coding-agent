"""`gaca mcp list/get` 的敏感值遮罩。

配置里的 API Key、Authorization 头、URL 查询参数直接打印会进终端历史、截图与聊天记录；
两个命令只用来核对服务结构，遮罩后仍能看出「配置了哪些键、值的大致长度」。
完整值以配置文件为准。
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote_plus, unquote, urlsplit, urlunsplit

__all__ = ["mask_args", "mask_mapping", "mask_secret", "mask_url"]

#: 键名命中即视为敏感：apiKey / api_key / accessKey / token / secret / password / authorization。
SENSITIVE_KEY_RE = re.compile(
    r"(?i)(api[-_]?key|access[-_]?key|secret|token|passw(?:or)?d|authorization|credential|^key$)"
)

#: 已知的鉴权方案前缀：保留 `Bearer` / `Basic`，只遮后半段。
_SCHEME_RE = re.compile(r"^(?P<scheme>(?:Bearer|Basic|Token|Bot)\s+)(?P<rest>.+)$", re.IGNORECASE)


def mask_secret(value: str) -> str:
    """保留首尾各 4 个字符；太短则整体遮掉。"""
    match = _SCHEME_RE.match(value.strip())
    if match:
        return f"{match.group('scheme')}{mask_secret(match.group('rest'))}"
    text = value.strip()
    if len(text) <= 12:
        return "***"
    return f"{text[:4]}…{text[-4:]}"


def _quote_masked(text: str) -> str:
    """URL 编码遮罩值，但保留 `…` / `***` 这种遮罩标记本身。

    `quote_plus(..., safe="…")` 对非 ASCII 的 safe 字符不生效（内部按 ASCII 编码 safe），
    所以分段编码再拼回省略号。
    """
    if text == "***":
        return text
    head, sep, tail = text.partition("…")
    if not sep:
        return quote_plus(text)
    return f"{quote_plus(head)}…{quote_plus(tail)}"


def mask_url(url: str) -> str:
    """遮罩查询串里敏感参数的值，其余参数与地址原样保留。"""
    parts = urlsplit(url)
    if not parts.query:
        return url
    masked_pairs: list[str] = []
    for pair in parts.query.split("&"):
        raw_key, sep, raw_value = pair.partition("=")
        if sep and raw_value and _is_sensitive(unquote(raw_key)):
            masked_pairs.append(f"{raw_key}={_quote_masked(mask_secret(unquote(raw_value)))}")
        else:
            masked_pairs.append(pair)
    return urlunsplit(parts._replace(query="&".join(masked_pairs)))


def mask_args(args: list[str]) -> list[str]:
    """遮罩命令行参数里的 `API_KEY=xxx` / `--token=xxx`。"""
    masked: list[str] = []
    for arg in args:
        head, sep, value = arg.partition("=")
        if sep and value and _is_sensitive(head.lstrip("-")):
            masked.append(f"{head}={mask_secret(value)}")
        else:
            masked.append(arg)
    return masked


def mask_mapping(data: dict[str, Any]) -> dict[str, Any]:
    """递归遮罩字典：敏感键的值、URL 类键的查询串；其余字段原样。"""
    masked: dict[str, Any] = {}
    for key, value in data.items():
        if isinstance(value, dict):
            masked[key] = mask_mapping(value)
        elif isinstance(value, list):
            masked[key] = [mask_mapping(item) if isinstance(item, dict) else item for item in value]
        elif isinstance(value, str):
            if key.lower().endswith("url"):
                masked[key] = mask_url(value)
            elif _is_sensitive(key):
                masked[key] = mask_secret(value)
            else:
                masked[key] = value
        else:
            masked[key] = value
    return masked


def _is_sensitive(key: object) -> bool:
    return bool(SENSITIVE_KEY_RE.search(str(key)))
