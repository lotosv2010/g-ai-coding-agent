---
description: 生成一对 MCP 服务端与客户端模块
---

为服务 `$ARGUMENTS` 生成一对模块：

- `src/g_ai_coding_agent/servers/<name>.py`：`FastMCP` 实例 + 一条占位工具
- `src/g_ai_coding_agent/mcps/<name>.py`：客户端接入函数，返回工具列表

约定：

- 服务端只暴露工具，不 import `agents/`。
- 客户端连接参数从 `config` 读取，不硬编码端口。
- 在 `.env.example` 里补对应端口变量。
