"""MCP 接入：把配置里的第三方 MCP 服务转成 LangChain 工具。

内置的知识库服务 `rag`（`mcps/rag.py`）也经这里连接，启动描述按 `rag_enabled` 追加，
不受 `mcp_enabled` 控制。配置沿用 Claude Desktop 的 `mcpServers` 结构，stdio（`command`/`args`/`env`/`cwd`）
与 remote（`url`/`headers`）都支持。依赖 `langchain.mcp.MCPAdapter` + `fastmcp`，
任何异常都软着陆成「无工具 + 错误说明」，调用方（`cli/repl.py`）据此降级而不崩会话。
规格见 `docs/specs/011-mcp-integration.md` 与 `docs/specs/015-rag-mcp-service.md`。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from langchain_core.tools import BaseTool

from g_ai_coding_agent.config import Settings
from g_ai_coding_agent.config.paths import MCP_DIR_NAME

from .rag import SERVER_NAME, rag_server_spec

__all__ = ["MCP_NAME_RE", "McpToolHandle", "check_mcp_server", "load_mcp_tools"]

#: 服务名会拼进工具名前缀并写进 JSON，限定为字母数字开头的常见标识符字符。
MCP_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]*$")


@dataclass(slots=True)
class McpToolHandle:
    """一次 MCP 连接的结果：可用工具 + 服务名 + 按服务分组的工具名 + 错误 + 关闭句柄。"""

    tools: list[BaseTool] = field(default_factory=list)
    servers: tuple[str, ...] = ()
    #: 服务名 → 该服务提供的工具名；供 `/mcp` 展示，不影响运行。
    tool_names: dict[str, tuple[str, ...]] = field(default_factory=dict)
    #: 服务名 → 连接失败的简要原因；其余服务可用时只跳过、不中断会话。
    failed: dict[str, str] = field(default_factory=dict)
    error: str | None = None
    _adapter: Any = None  # MCPAdapter | None

    @property
    def failure_note(self) -> str:
        """连接失败的服务与原因，一句话；全部可用时为空串。"""
        return "、".join(f"{name}（{reason}）" for name, reason in self.failed.items())

    async def aclose(self) -> None:
        """关闭 adapter（幂等）；Windows 上不关会残留 node / chromium 孤儿进程。"""
        adapter, self._adapter = self._adapter, None
        if adapter is None:
            return
        try:
            await adapter.__aexit__(None, None, None)
        except Exception:  # noqa: BLE001 - 关闭失败不该阻塞退出
            ...


def _group_tools(names: list[str], servers: tuple[str, ...]) -> dict[str, tuple[str, ...]]:
    """把工具名归到各自的服务。

    单服务时 `MCPConfigTransport` 不加前缀，全部归它；多服务时工具名是
    `{server}_{tool}`，按「最长服务名优先」匹配前缀，匹配不上的丢进第一个服务。
    """
    if not servers:
        return {}
    if len(servers) == 1:
        return {servers[0]: tuple(names)}
    ordered = sorted(servers, key=len, reverse=True)
    grouped: dict[str, list[str]] = {server: [] for server in servers}
    for name in names:
        for server in ordered:
            if name.startswith(f"{server}_"):
                grouped[server].append(name)
                break
        else:
            grouped[servers[0]].append(name)
    return {server: tuple(items) for server, items in grouped.items()}


def _brief_reason(exc: BaseException | None) -> str:
    """取异常链最内层的文案。

    `MCPConfigTransport` 抛的是包了一层的 `ExceptionGroup`，`str()` 只有
    「unhandled errors in a TaskGroup」，真正的 `MCPError: Connection closed`
    / `Server returned an error response` 在最里层。
    """
    while exc is not None and (nested := getattr(exc, "exceptions", None)):
        exc = nested[-1]
    return (str(exc).strip() if exc is not None else "") or "未知错误"


#: SDK 的错误文案不带排查方向；命中时在原文后追加一句提示，其余文案原样保留。
_REASON_HINTS = {
    "Connection closed": "服务进程启动后即退出，常见于首次运行需下载包、Node 版本不符或命令不存在",
    "Server returned an error response": "远程服务返回 4xx/5xx，常见于鉴权头（token）无效、过期或不完整",
}


def _failure_reason(exc: BaseException | None) -> str:
    """连接失败的汇报文案：最内层异常文案，命中 `_REASON_HINTS` 时追加排查方向。"""
    brief = _brief_reason(exc)
    hint = _REASON_HINTS.get(brief)
    return f"{brief}，{hint}" if hint else brief


class _ConnectFailureCollector(logging.Filter):
    """收集 `MCPConfigTransport` 的「连接失败，已跳过」告警并拦下记录。

    fastmcp 对每个连不上的后端打一条 `warning` 且带 `exc_info=True`，多服务时整屏
    Rich traceback，与服务仍可继续的事实不符；拦下后只用一句话汇报服务名与根因。
    """

    _PREFIX = "Failed to connect to MCP server"

    def __init__(self) -> None:
        super().__init__()
        self.failed: dict[str, str] = {}

    def filter(self, record: logging.LogRecord) -> bool:
        if not record.getMessage().startswith(self._PREFIX):
            return True
        name = str(record.args[0]) if record.args else "?"
        self.failed[name] = _failure_reason(record.exc_info[1] if record.exc_info else None)
        return False


def check_mcp_server(name: str, server: dict[str, Any]) -> str | None:
    """校验单个 MCP 服务配置，返回中文错误文案；通过返回 `None`。

    fastmcp 的 `MCPConfig.from_dict` 对缺字段、类型错误统一报
    `At least one of 'tools', 'include_tags', or 'exclude_tags' is required`，
    用户看不懂，所以先自己检查 `command` / `url`，再让 `from_dict` 兜底校验其余字段。
    只做校验，不走 `to_dict()` 往返——往返会注入 `transport` 等默认字段污染用户配置。
    """
    if not name:
        return "MCP 服务名不能为空。"
    if not MCP_NAME_RE.match(name):
        return f"MCP 服务名 {name!r} 无效：只能用字母、数字、下划线、点和短横线，且不能以符号开头。"
    if not isinstance(server, dict):
        return f"MCP 服务 {name} 的配置必须是对象。"
    command = server.get("command")
    url = server.get("url")
    if command is not None and (not isinstance(command, str) or not command.strip()):
        return f"MCP 服务 {name} 的 command 必须是非空字符串。"
    if url is not None and (not isinstance(url, str) or not url.strip()):
        return f"MCP 服务 {name} 的 url 必须是非空字符串。"
    if not command and not url:
        return f"MCP 服务 {name} 需要配置 command（本地进程）或 url（远程服务）之一。"
    try:
        from fastmcp.mcp_config import MCPConfig

        MCPConfig.from_dict({"mcpServers": {name: server}})
    except Exception as exc:  # noqa: BLE001 - 校验失败只需文案
        return f"MCP 服务 {name} 配置无效：{exc}"
    return None


def _with_default_cwd(servers: dict[str, Any], state_dir: Path | None) -> dict[str, Any]:
    """给未配置 `cwd` 的 stdio 服务落一个专用工作目录。

    子进程否则继承 gaca 的启动目录，浏览器 profile、截图、下载文件会留在用户目录里；
    显式配置的 `cwd` 优先，远程服务不受影响。
    """
    if state_dir is None:
        return servers
    prepared: dict[str, Any] = {}
    for name, raw in servers.items():
        cfg: Any = dict(raw) if isinstance(raw, dict) else raw
        if isinstance(cfg, dict) and cfg.get("command") and not cfg.get("cwd"):
            workdir = state_dir / MCP_DIR_NAME / name
            workdir.mkdir(parents=True, exist_ok=True)
            cfg["cwd"] = str(workdir)
        prepared[name] = cfg
    return prepared


async def load_mcp_tools(
    settings: Settings,
    *,
    state_dir: Path | None = None,
    project_root: Path | None = None,
) -> McpToolHandle:
    """按配置拉起 MCP 服务并返回工具；未启用或失败时返回空句柄。

    `state_dir` 给 stdio 服务提供缺省工作目录，避免子进程把产物写进启动目录；
    `project_root` 传给内置 rag 服务，让它读到该项目级的 `.gaca/config.json`。
    内置 rag 服务由 `rag_enabled` 单独控制，不受 `mcp_enabled` 约束。

    优先级：`mcp_enabled` 是第三方服务的总开关，关着时整张 `mcpServers` 都不生效
    （包括用户自定义的同名 `rag`）；开着时，同名条目以用户配置为准，可指向远程或
    自定义启动方式。
    """
    own = rag_server_spec(settings, project_root=project_root or Path.cwd())
    servers: dict[str, Any] = dict(settings.mcp_servers or {}) if settings.mcp_enabled else {}
    if own is not None and SERVER_NAME not in servers:
        servers[SERVER_NAME] = own
    if not servers:
        return McpToolHandle(
            error="MCP 已启用，但还没有配置任何服务（运行 `gaca mcp add` 添加）。"
            if settings.mcp_enabled
            else None
        )
    servers = _with_default_cwd(servers, state_dir)
    collector = _ConnectFailureCollector()
    try:
        # 多服务合成时 fastmcp 会对每个已连接后端打一条「Proxy detected connected client…」INFO，
        # 纯噪音；真正的失败仍以异常抛出，不靠这行日志。
        logging.getLogger("fastmcp.server.providers.proxy").setLevel(logging.WARNING)

        # 连接失败的 warning 带完整 traceback，由收集器拦下、改成一句话汇报。
        connect_logger = logging.getLogger("fastmcp.client.transports.config")
        connect_logger.addFilter(collector)
        try:
            # 导入 langchain.mcp 会发 Beta 警告；contextvar 在 with 块外失效，
            # 所以 beta 模块的 import 必须写在 with 块内。
            from langchain_core._api import suppress_langchain_beta_warning

            with suppress_langchain_beta_warning():
                from fastmcp import Client
                from fastmcp.client.transports import MCPConfigTransport
                from fastmcp.mcp_config import MCPConfig
                from langchain.mcp import MCPAdapter

            # 归一化后的字段名要还原成 fastmcp 认识的 mcpServers，否则报「No MCP servers defined」。
            config = MCPConfig.from_dict({"mcpServers": servers})
            client = Client(
                MCPConfigTransport(config),
                mode="legacy",  # 第三方托管 MCP 必须 legacy，否则卡协议协商
                timeout=300,
            )
            adapter = MCPAdapter(client)
            tools = await adapter.list_tools()
            names = [tool.name for tool in tools]
            return McpToolHandle(
                tools=tools,
                servers=tuple(servers),
                tool_names=_group_tools(names, tuple(servers)),
                failed=dict(collector.failed),
                _adapter=adapter,
            )
        finally:
            connect_logger.removeFilter(collector)
    except Exception as exc:  # noqa: BLE001 - 启动 / 协议错误统一降级
        handle = McpToolHandle(failed=dict(collector.failed))
        detail = handle.failure_note
        handle.error = f"MCP 服务启动失败：{detail}；{exc}" if detail else f"MCP 服务启动失败：{exc}"
        return handle
