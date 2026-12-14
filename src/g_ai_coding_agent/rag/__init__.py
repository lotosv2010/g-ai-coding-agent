"""百炼业务库：知识库检索（只读）与管理客户端（写侧，仅供 `gaca kb`）。

```python
from g_ai_coding_agent.rag import build_rag_client, format_rag_result
from g_ai_coding_agent.rag.bailian import build_bailian_client
```

`bailian` 不在此导出，与 `tools/__init__.py` 不导出写侧的先例一致；Agent 侧只经
`servers/rag.py` 拿到只读工具。规格见 `docs/specs/013-rag-knowledge-base.md`、
`docs/specs/014-bailian-knowledge-base-admin.md`、`docs/specs/015-rag-mcp-service.md`。
"""

from __future__ import annotations

from .errors import RagConfigError, RagError
from .search import (
    DEFAULT_MAX_RESULTS,
    RAG_SEARCH_PATH,
    RagClient,
    RagNode,
    RagResult,
    build_rag_client,
    format_rag_result,
)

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
