"""冒烟检查：内置 `rag` MCP 服务的协议、工具清单与入参 schema。

不联网、不依赖 `tests/`（仓库规则），验证的是「子进程能起来 + 工具签名与 015 一致」：

    uv run python scripts/check_rag_mcp.py --project-root .

未启用知识库时直接返回 0（没有服务可查）；启用但配置不全时 `kb_list` 会返回
配置提示文本，脚本把它当正常输出（错误软着陆正是契约的一部分）。
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from fastmcp import Client
from fastmcp.client.transports import StdioTransport

from g_ai_coding_agent.config import get_settings, set_project_root
from g_ai_coding_agent.mcps.rag import rag_server_spec

EXPECTED_TOOLS = ["kb_list", "kb_search"]

#: (工具, 参数, schema 键, 期望值)；与 `servers/rag.py` 的 `Field` 约束一一对应。
EXPECTED_SCHEMA = (
    ("kb_search", "query", "minLength", 1),
    ("kb_search", "query", "maxLength", 500),
    ("kb_search", "max_results", "minimum", 1),
    ("kb_search", "max_results", "maximum", 20),
)


def _constraint(prop: dict, key: str) -> object | None:
    """取参数约束。Optional 参数（`int | None`）的约束在 `anyOf` 的非 null 分支里。"""
    if key in prop:
        return prop[key]
    for branch in prop.get("anyOf", ()):
        if key in branch:
            return branch[key]
    return None


async def main(project_root: Path) -> int:
    set_project_root(project_root)
    get_settings.cache_clear()
    spec = rag_server_spec(get_settings(), project_root=project_root)
    if spec is None:
        print("知识库未启用（GAI_RAG_ENABLED / ragEnabled=false），无需检查。")
        return 0

    transport = StdioTransport(
        command=spec["command"],
        args=list(spec["args"]),
        env=spec.get("env"),
        cwd=spec.get("cwd"),
    )
    async with Client(transport) as client:
        tools = {tool.name: tool for tool in await client.list_tools()}
        if sorted(tools) != EXPECTED_TOOLS:
            print(f"工具清单不符：期望 {EXPECTED_TOOLS}，实际 {sorted(tools)}", file=sys.stderr)
            return 1

        for tool_name, param, key, expected in EXPECTED_SCHEMA:
            tool = tools[tool_name]
            schema = getattr(tool, "input_schema", None) or tool.inputSchema
            prop = schema.get("properties", {}).get(param, {})
            actual = _constraint(prop, key)
            if actual != expected:
                print(
                    f"{tool_name}.{param} 的 {key} 期望 {expected}，实际 {actual}",
                    file=sys.stderr,
                )
                return 1

        result = await client.call_tool("kb_list", {})
        text = "".join(
            block.text for block in result.content if getattr(block, "type", "") == "text"
        )
        print(f"kb_list：{text.splitlines()[0] if text else '（空响应）'}")

    print("rag MCP 服务检查通过。")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="检查内置 rag MCP 服务。")
    parser.add_argument(
        "--project-root",
        type=Path,
        default=Path.cwd(),
        help="项目根目录；用于读取项目级 .gaca/config.json。",
    )
    raise SystemExit(asyncio.run(main(parser.parse_args().project_root.resolve())))
