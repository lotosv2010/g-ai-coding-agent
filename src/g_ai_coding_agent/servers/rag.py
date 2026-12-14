"""百炼知识库 MCP 服务端（stdio，只读）。

- 薄壳：工具实现全在 `rag/`（`build_rag_client` / `format_rag_result`），本模块只做签名、
  错误软着陆与 stdio 启动，规格见 `docs/specs/015-rag-mcp-service.md`。
- 启动：`python -m g_ai_coding_agent.servers.rag [--project-root DIR]`，由 `mcps/rag.py` 注册。
- **stdout 是 JSON-RPC 通道**：这里不得 `print`，日志只走 `logging`（默认 stderr）；
  `show_banner=False` 也是硬要求——banner 会查新版本并发网络请求。
"""

from __future__ import annotations

import argparse
import logging
from pathlib import Path
from typing import Annotated

from fastmcp import FastMCP
from pydantic import Field

from g_ai_coding_agent.config import get_settings, set_project_root
from g_ai_coding_agent.rag import (
    DEFAULT_MAX_RESULTS,
    RagClient,
    RagError,
    build_rag_client,
    format_rag_result,
)

__all__ = ["kb_list", "kb_search", "main", "mcp"]

logger = logging.getLogger(__name__)

mcp = FastMCP(
    "rag",
    instructions=(
        "企业知识库检索（只读）：查公司规范、内部文档与历史方案的原文片段。"
        "收到相关问题时先检索再回答，回答里标出文档名与章节；检索不到就直说没有命中。"
    ),
)

#: 客户端不缓存：每次工具调用都重读配置，`/rag` 与 MCP 工具因此总看同一份磁盘状态
#: （改完 `~/.gaca/config.json` 无需重启会话）。`httpx` 连接池在 `rag/search.py` 内复用，
#: 重建 `RagClient` 不付连接成本。
def _rag() -> RagClient:
    """按当前配置取客户端；未启用或配置不全时抛 `RagConfigError`（`RagError` 子类）。"""
    get_settings.cache_clear()
    client = build_rag_client(get_settings())
    if client is None:
        raise RagError(
            "知识库检索未启用：在 `gaca init` 的「知识库」项里打开，"
            "或设置 GAI_RAG_ENABLED=true 后重试。"
        )
    return client


@mcp.tool(
    name="kb_search",
    description="查企业知识库，返回命中片段的原文与来源（文档名、章节、相似度）。",
)
def kb_search(
    query: Annotated[
        str,
        Field(min_length=1, max_length=500, description="检索问题或关键词，用自然语言。"),
    ],
    knowledge_base: Annotated[
        str | None,
        Field(
            max_length=64,
            description="可选：知识库别名，留空则检索该检索服务绑定的全部知识库。",
        ),
    ] = None,
    max_results: Annotated[
        int | None,
        Field(ge=1, le=20, description="可选：返回条数上限，默认 5。"),
    ] = None,
) -> str:
    try:
        result = _rag().search(
            query,
            knowledge_base=knowledge_base,
            max_results=max_results or DEFAULT_MAX_RESULTS,
        )
    except RagError as exc:
        return str(exc)
    return format_rag_result(result)


@mcp.tool(
    name="kb_list",
    description="列出本地配置的知识库别名，不发网络请求。",
)
def kb_list() -> str:
    try:
        client = _rag()
    except RagError as exc:
        return str(exc)
    if not client.knowledge_bases:
        return (
            "未配置知识库别名；`kb_search` 留空 knowledge_base 时"
            "会检索该检索服务绑定的全部知识库。"
        )
    lines = ["可用知识库别名（knowledge_base 参数取值）："]
    lines.extend(
        f"- {alias}：{pipeline_id}" for alias, pipeline_id in client.knowledge_bases.items()
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    """解析 `--project-root` 后以 stdio 启动服务。"""
    parser = argparse.ArgumentParser(
        prog="gaca-rag-mcp",
        description="百炼知识库 MCP 服务端（stdio，只读）。",
    )
    parser.add_argument(
        "--project-root",
        type=Path,
        default=None,
        help="项目根目录；用于读取项目级 .gaca/config.json。",
    )
    args, unknown = parser.parse_known_args(argv)
    if unknown:
        # 启动描述由本仓库控制；这里的未知参数多半是版本错配（旧客户端 + 新服务端）。
        # 只告警并继续，避免整个会话表现为「Connection closed」。
        logger.warning("忽略未知参数：%s", " ".join(unknown))

    if args.project_root is not None:
        # 顺序与 `cli/main.py::_prepare` 一致：先设根，再清缓存，否则读到旧的项目配置。
        set_project_root(args.project_root.expanduser().resolve())
        get_settings.cache_clear()

    mcp.run(transport="stdio", show_banner=False)


if __name__ == "__main__":
    main()
