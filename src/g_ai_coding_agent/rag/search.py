"""阿里云百炼知识库检索：只读客户端与结果格式化。

- 走「知识检索服务（agent 驱动）」HTTP 接口：一个已发布的 `agent_id` + 自然语言 `query`；
  TopK、相似度阈值、rerank 等策略都在控制台的检索服务里配置，接口没有对应参数。
- 本模块只依赖标准库、httpx、pydantic，不 import langchain / agents / cli；
  MCP 薄壳在 `servers/rag.py`，规格见 `docs/specs/015-rag-mcp-service.md`。
"""

from __future__ import annotations

import atexit
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from g_ai_coding_agent.config import Settings
from g_ai_coding_agent.config.defaults import (
    RAG_BASE_URL_TEMPLATE,
    RAG_MAX_OUTPUT_CHARS,
    RAG_TIMEOUT_SECONDS,
)

from .errors import RagConfigError, RagError

__all__ = [
    "DEFAULT_MAX_RESULTS",
    "RAG_SEARCH_PATH",
    "RagClient",
    "RagConfigError",
    "RagError",
    "RagNode",
    "RagResult",
    "build_rag_client",
    "format_rag_result",
]

#: 知识检索服务的固定路径，域名由 `RAG_BASE_URL_TEMPLATE` 按业务空间拼出。
RAG_SEARCH_PATH = "/api/v1/indices/knowledge/search"

#: `kb_search` 未指定条数时回给模型的默认条数（服务端已按策略召回，这里只截断）。
DEFAULT_MAX_RESULTS = 5

#: 429 / `THROTTLING*` 时退避重试的等待上限；`Retry-After` 超过它也只等这么久。
RETRY_MAX_SECONDS = 2.0

#: 没有 `Retry-After` 时的固定退避。
RETRY_DELAY_SECONDS = 0.5

#: 进程级共享的连接池：会话里可能连发多次检索，复用 TLS 连接省掉重复握手。
#: `httpx` 仍延迟导入——未启用 RAG 的进程不付出它的 import 成本。
_http_client: Any = None
_http_lock = threading.Lock()


def _http() -> Any:
    """取共享的 `httpx.Client`；超时按请求覆盖，所以不建在连接池上。"""
    global _http_client
    if _http_client is None:
        with _http_lock:
            if _http_client is None:
                import httpx

                client = httpx.Client()
                atexit.register(client.close)
                _http_client = client
    return _http_client


@dataclass(frozen=True, slots=True)
class RagNode:
    """一条命中片段；`metadata` 里按知识库类型可能缺失的字段一律收敛成 `None`。"""

    score: float
    text: str
    doc_name: str | None = None
    title: str | None = None
    hier_title: str | None = None


@dataclass(frozen=True, slots=True)
class RagResult:
    """一次检索的结果；`total` 是服务端总数，`nodes` 已按本地上限截断。"""

    query: str
    nodes: list[RagNode]
    total: int
    cost_time_ms: int | None = None


@dataclass(frozen=True, slots=True)
class RagClient:
    """知识检索服务的纯函数客户端：一次 `search` 一个 HTTP 请求，复用进程级连接池。"""

    api_key: str
    workspace_id: str
    agent_id: str
    timeout: float = RAG_TIMEOUT_SECONDS
    knowledge_bases: dict[str, str] = field(default_factory=dict)

    @property
    def endpoint(self) -> str:
        """检索 endpoint；知识库目前只在华北2（北京）与新加坡可用。"""
        base = RAG_BASE_URL_TEMPLATE.format(workspace_id=self.workspace_id).rstrip("/")
        return f"{base}{RAG_SEARCH_PATH}"

    def _post(self, httpx: Any, body: dict[str, Any]) -> Any:
        """发起检索请求；限流时按 `Retry-After` 退避重试一次。

        标准版每 10 秒 10 次，模型一次回答可能连发多次 `kb_search`；一次有界重试
        能挡掉瞬时触发，又不会让调用方长时间等待。
        """
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        response = _http().post(
            self.endpoint, headers=headers, json=body, timeout=self.timeout
        )
        if not _throttled(response):
            return response
        time.sleep(_retry_delay(response))
        return _http().post(
            self.endpoint, headers=headers, json=body, timeout=self.timeout
        )

    def search(
        self,
        query: str,
        *,
        knowledge_base: str | None = None,
        max_results: int | None = None,
    ) -> RagResult:
        """检索知识库；失败一律抛 `RagError`（消息可直接展示）。"""
        text = (query or "").strip()
        if not text:
            raise RagError("检索问题不能为空。")

        body: dict[str, Any] = {"agent_id": self.agent_id, "query": text}
        if knowledge_base:
            alias = knowledge_base.strip()
            pipeline_id = self.knowledge_bases.get(alias)
            if not pipeline_id:
                known = "、".join(sorted(self.knowledge_bases)) or "（未配置别名）"
                raise RagError(f"未知知识库别名「{alias}」；可用别名：{known}。")
            body["kb_search_configs"] = [{"id": pipeline_id}]

        # 延迟导入：未启用 RAG 的会话不付出 httpx 的 import 成本。
        import httpx

        try:
            response = self._post(httpx, body)
        except httpx.TimeoutException as exc:
            raise RagError(
                f"检索超时（{self.timeout:g}s），可调大 rag_timeout_seconds 后重试。"
            ) from exc
        except httpx.HTTPError as exc:
            raise RagError(f"检索失败：{exc}") from exc

        payload = _json_object(response)
        code = str(payload.get("code") or "")
        if response.status_code in (401, 403) or code == "InvalidApiKey":
            raise RagError("百炼 API Key 无效或缺失，请检查 rag_api_key。")
        if response.status_code == 429 or code.upper().startswith("THROTTLING"):
            raise RagError("知识库限流（标准版每 10 秒 10 次），请稍后重试。")
        if response.status_code >= 400 or payload.get("success") is False:
            raise RagError(_failure_text(response.status_code, code, payload.get("message")))
        if not payload:
            raise RagError(f"检索失败（HTTP {response.status_code}）：响应不是 JSON 对象。")

        data = payload.get("data")
        data = data if isinstance(data, dict) else {}
        nodes = _parse_nodes(data.get("nodes"))

        total = data.get("total")
        total = total if isinstance(total, int) else len(nodes)
        cost_time = data.get("cost_time")

        if max_results is not None and max_results > 0:
            nodes = nodes[:max_results]
        return RagResult(
            query=text,
            nodes=nodes,
            total=total,
            cost_time_ms=cost_time if isinstance(cost_time, int) else None,
        )


def build_rag_client(settings: Settings) -> RagClient | None:
    """按配置构造客户端；未启用返回 `None`，启用但缺配置抛 `RagConfigError`。"""
    if not settings.rag_enabled:
        return None

    api_key = settings.rag_api_key.get_secret_value().strip() if settings.rag_api_key else ""
    workspace_id = (settings.rag_workspace_id or "").strip()
    agent_id = (settings.rag_agent_id or "").strip()
    missing = [
        name
        for name, value in (
            ("rag_api_key", api_key),
            ("rag_workspace_id", workspace_id),
            ("rag_agent_id", agent_id),
        )
        if not value
    ]
    if missing:
        raise RagConfigError(
            "知识库未配置：缺少 "
            + "、".join(missing)
            + "；写入 `~/.gaca/config.json` 或设置 `GAI_*` 环境变量后重试。"
        )

    timeout = (
        settings.rag_timeout_seconds
        if settings.rag_timeout_seconds > 0
        else RAG_TIMEOUT_SECONDS
    )
    return RagClient(
        api_key=api_key,
        workspace_id=workspace_id,
        agent_id=agent_id,
        timeout=timeout,
        knowledge_bases=dict(settings.rag_knowledge_bases or {}),
    )


def format_rag_result(result: RagResult, max_chars: int = RAG_MAX_OUTPUT_CHARS) -> str:
    """把检索结果拼成回给模型的纯文本；超过 `max_chars` 截断并注明。"""
    if not result.nodes:
        return f"没有命中：{result.query} 未检索到相关内容；可换个说法重试。"

    head = f"命中 {len(result.nodes)} 条（共 {result.total}"
    if result.cost_time_ms is not None:
        head += f"，耗时 {result.cost_time_ms}ms"
    head += "）"

    blocks = [head]
    for index, node in enumerate(result.nodes, start=1):
        source = " · ".join(
            part for part in (node.doc_name, node.hier_title or node.title) if part
        )
        title = (
            f"[{index}] {source} · 相似度 {node.score:.2f}"
            if source
            else f"[{index}] 相似度 {node.score:.2f}"
        )
        blocks.append(f"{title}\n{node.text or '（无正文）'}")

    text = "\n\n".join(blocks)
    if len(text) > max_chars:
        text = f"{text[:max_chars]}\n（已截断，可用更精确的问题重试）"
    return text


def _json_object(response: Any) -> dict[str, Any]:
    """响应体解析成 dict；不是 JSON 对象时返回空字典，由调用方报错。"""
    try:
        data = response.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _throttled(response: Any) -> bool:
    """429 或 `code` 以 `THROTTLING` 开头：两种情况都值得退避重试一次。"""
    if response.status_code == 429:
        return True
    code = str(_json_object(response).get("code") or "")
    return code.upper().startswith("THROTTLING")


def _retry_delay(response: Any) -> float:
    """优先用 `Retry-After`（秒）；缺失或不是数字时用固定值，统一封顶。"""
    try:
        delay = float(response.headers.get("Retry-After", ""))
    except (TypeError, ValueError):
        delay = RETRY_DELAY_SECONDS
    return min(max(delay, 0.0), RETRY_MAX_SECONDS)


def _failure_text(status: int, code: str, message: Any) -> str:
    """把服务端的 `code` / `message` 原样带出来，便于对照控制台配置排查。"""
    detail = " ".join(part for part in (code.strip(), str(message or "").strip()) if part)
    return f"检索失败（HTTP {status}）：{detail or '未知错误'}"


def _parse_nodes(raw: Any) -> list[RagNode]:
    """`nodes` 只取稳定字段；`metadata` 里按知识库类型变化的字段不做假设。"""
    if not isinstance(raw, list):
        return []
    nodes: list[RagNode] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        metadata = item.get("metadata")
        meta = metadata if isinstance(metadata, dict) else {}
        nodes.append(
            RagNode(
                score=_as_float(item.get("score")),
                text=str(item.get("text") or "").strip(),
                doc_name=_as_text(meta.get("doc_name")),
                title=_as_text(meta.get("title")),
                hier_title=_as_text(meta.get("hier_title")),
            )
        )
    return nodes


def _as_float(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _as_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None
