"""内置 `rag` MCP 服务的启动描述：把 `Settings` 翻译成一条 stdio 服务配置。

连接逻辑仍走 `mcps/client.py`（配置驱动），本模块只决定用哪个解释器、带哪些参数与环境变量。
规格见 `docs/specs/015-rag-mcp-service.md`。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

from g_ai_coding_agent.config import Settings

__all__ = ["ENV_PREFIX", "SERVER_NAME", "rag_server_spec"]

#: 内置服务名；多服务时也是工具名前缀（`rag_kb_search`）。
SERVER_NAME = "rag"

#: 只透传知识库相关变量：`GAI_*` 里还有 provider 的密钥，`mcpServers` 会被
#: `gaca mcp list/get` 展示，不该把无关密钥写进第二份。
ENV_PREFIX = "GAI_RAG_"


def rag_server_spec(settings: Settings, *, project_root: Path) -> dict[str, Any] | None:
    """`rag_enabled` 关时返回 `None`；开时给出本地 fastmcp 服务的启动描述。"""
    if not settings.rag_enabled:
        return None
    env = {key: value for key, value in os.environ.items() if key.startswith(ENV_PREFIX)}
    env.setdefault("PYTHONUTF8", "1")
    return {
        "command": sys.executable,
        "args": [
            "-m",
            "g_ai_coding_agent.servers.rag",
            "--project-root",
            str(project_root),
        ],
        "env": env,
    }
