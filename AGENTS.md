# AGENTS.md

本文件是长期记忆，记录项目结构、命令与已知坑，供所有 AI 编码器读取。

## 项目结构

见 `README.md` 与 `docs/architecture.md`。核心分层：

```
config ← llm / runtime ← tools / toolkits / mcps ← agents ← cli
```

## 常用命令

```bash
uv sync                      # 安装依赖
uv run gai --help            # CLI 入口
uv run pytest -q             # 测试
uv run ruff check src tests  # 静态检查
pwsh -File scripts/setup-sandbox.ps1   # 初始化 WSL2 沙盒（后续阶段）
```

## 已知坑

### deepagents

- `create_deep_agent(permissions=...)` 必须传给 `create_deep_agent` 本身，传给 `FilesystemMiddleware` 无效。
- 自定义沙盒继承 `BaseSandbox`，只需实现 `execute()` / `upload_files()` / `download_files()` / `id`；其余文件操作都由 `execute()` 派生。

### fastmcp / MCP

- 第三方托管 MCP 需要 `fastmcp.Client(transport, mode="legacy")`，否则会卡在协议协商。
- LangChain 侧用 `langchain.mcp.MCPAdapter`（来自 `langchain[mcp]` extra），不是 `langchain-mcp-adapters`。
- 带鉴权头的远程 MCP 用 `StreamableHttpTransport(url, headers={...})`。

### WSL2

- 调用统一走 `runtime/wsl.py`，命令体用 base64 传输，避免引号与编码损坏。
- Windows 侧必须显式 `encoding="utf-8"` 并加 `CREATE_NO_WINDOW`，否则中文输出会按 GBK 解码出错。
- 路径映射：`D:\...` ↔ `/mnt/d/...`；`/mnt/d` 上的 I/O 明显慢于 ext4，请把仓库放在沙盒发行版内部。

### 编码

- 全仓库 UTF-8，无 BOM。
