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

__all__ = ["ENV_KEYS", "SERVER_NAME", "rag_server_spec"]

#: 内置服务名；多服务时也是工具名前缀（`rag_kb_search`）。
SERVER_NAME = "rag"

#: 显式透传给子进程的环境变量白名单。
#:
#: 只放检索链路真正需要的字段：AccessKey 与类目 ID 属于 `gaca kb` 的写侧，
#: 不进只读服务进程；`GAI_*` 里还有 provider 密钥，也不该整体搬进 `mcpServers`。
#: 比较时统一转大写——环境变量名在 Windows 上本就不区分大小写。
ENV_KEYS = (
    "GAI_RAG_ENABLED",
    "GAI_RAG_API_KEY",
    "GAI_RAG_WORKSPACE_ID",
    "GAI_RAG_AGENT_ID",
    "GAI_RAG_KNOWLEDGE_BASES",
    "GAI_RAG_TIMEOUT_SECONDS",
)


def rag_server_spec(settings: Settings, *, project_root: Path) -> dict[str, Any] | None:
    """`rag_enabled` 关时返回 `None`；开时给出本地 fastmcp 服务的启动描述。"""
    if not settings.rag_enabled:
        return None
    wanted = {key.upper() for key in ENV_KEYS}
    env = {key: value for key, value in os.environ.items() if key.upper() in wanted}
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
        # 工作目录就是项目根：不落到状态目录下的空壳目录，也让
        # `mcps/client.py::_with_default_cwd` 跳过它（那里只补缺省 cwd 的服务）。
        "cwd": str(project_root),
    }
