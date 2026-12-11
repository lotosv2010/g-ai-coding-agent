"""MCP 接入：把配置里的第三方 MCP 服务转成 LangChain 工具。

配置沿用 Claude Desktop 的 `mcpServers` 结构，stdio（`command`/`args`/`env`/`cwd`）
与 remote（`url`/`headers`）都支持。依赖 `langchain.mcp.MCPAdapter` + `fastmcp`，
任何异常都软着陆成「无工具 + 错误说明」，调用方（`cli/repl.py`）据此降级而不崩会话。
规格见 `docs/specs/011-mcp-integration.md`。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from langchain_core.tools import BaseTool

from g_ai_coding_agent.config import Settings

__all__ = ["McpToolHandle", "check_mcp_server", "load_mcp_tools"]


@dataclass(slots=True)
class McpToolHandle:
    """一次 MCP 连接的结果：可用工具 + 服务名 + 按服务分组的工具名 + 错误 + 关闭句柄。"""

    tools: list[BaseTool] = field(default_factory=list)
    servers: tuple[str, ...] = ()
    #: 服务名 → 该服务提供的工具名；供 `/mcp` 展示，不影响运行。
    tool_names: dict[str, tuple[str, ...]] = field(default_factory=dict)
    error: str | None = None
    _adapter: Any = None  # MCPAdapter | None

    @property
    def enabled(self) -> bool:
        return bool(self.tools)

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


def check_mcp_server(name: str, server: dict[str, Any]) -> str | None:
    """校验单个 MCP 服务配置，返回中文错误文案；通过返回 `None`。

    fastmcp 的 `MCPConfig.from_dict` 对缺字段、类型错误统一报
    `At least one of 'tools', 'include_tags', or 'exclude_tags' is required`，
    用户看不懂，所以先自己检查 `command` / `url`，再让 `from_dict` 兜底校验其余字段。
    只做校验，不走 `to_dict()` 往返——往返会注入 `transport` 等默认字段污染用户配置。
    """
    if not name:
        return "MCP 服务名不能为空。"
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


async def load_mcp_tools(settings: Settings) -> McpToolHandle:
    """按配置拉起 MCP 服务并返回工具；未启用或失败时返回空句柄。"""
    if not settings.mcp_enabled:
        return McpToolHandle()
    servers = settings.mcp_servers or {}
    if not servers:
        return McpToolHandle(error="MCP 已启用，但还没有配置任何服务（运行 `gaca init` 添加）。")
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
            _adapter=adapter,
        )
    except Exception as exc:  # noqa: BLE001 - 启动 / 协议错误统一降级
        return McpToolHandle(error=f"MCP 服务启动失败：{exc}")
