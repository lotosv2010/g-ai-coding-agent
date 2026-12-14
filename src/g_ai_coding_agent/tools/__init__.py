"""工具层：`@tool` 装饰的可调用工具，不依赖 `deepagents`。

知识库工具不再在这里构造：`kb_search` / `kb_list` 由本地 MCP 服务 `servers/rag.py`
提供（见 `docs/specs/015-rag-mcp-service.md`）。
"""

from __future__ import annotations

from .memory import RememberInput, append_note, build_remember_tool, note_filename, note_path

__all__ = [
    "RememberInput",
    "append_note",
    "build_remember_tool",
    "note_filename",
    "note_path",
]
