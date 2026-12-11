"""MCP 接入层：把外部 MCP 服务转成 LangChain 工具，只依赖 `config`。"""

from __future__ import annotations

from .client import McpToolHandle, check_mcp_server, load_mcp_tools

__all__ = ["McpToolHandle", "check_mcp_server", "load_mcp_tools"]
