# 已知坑

编码过程中踩过的非显而易见问题，按主题记录。项目规则见 `CLAUDE.md`，项目要求见 `docs/requirements.md`。

## 常用命令

```bash
uv sync                                  # 安装依赖
uv run gaca --help                        # CLI 入口
uv run pytest -q                         # 测试
uv run ruff check src tests              # 静态检查
pwsh -File scripts/setup-sandbox.ps1     # 初始化 Lima 沙盒（后续阶段）
```

## deepagents

- `create_deep_agent(permissions=...)` 必须传给 `create_deep_agent` 本身，传给 `FilesystemMiddleware` 无效。
- 自定义沙盒继承 `BaseSandbox`，只需实现 `execute()` / `upload_files()` / `download_files()` / `id`；其余文件操作都由 `execute()` 派生。

## fastmcp / MCP

- 第三方托管 MCP 需要 `fastmcp.Client(transport, mode="legacy")`，否则会卡在协议协商。
- LangChain 侧用 `langchain.mcp.MCPAdapter`（来自 `langchain[mcp]` extra），不是 `langchain-mcp-adapters`。
- 带鉴权头的远程 MCP 用 `StreamableHttpTransport(url, headers={...})`。

## Lima

- 调用统一走 `runtime/lima.py`，命令体用 base64 传输，避免引号与编码损坏。
- Windows 侧必须显式 `encoding="utf-8"` 并加 `CREATE_NO_WINDOW`，否则中文输出会按 GBK 解码出错。
- Lima 在 Windows 上依赖 WSL2 或 Hyper-V 作为虚拟化后端，落地前先确认 `limactl --version` 可用。
- 宿主机与实例之间的挂载 I/O 慢于实例内部磁盘，仓库应放在实例内部。

## 编码

- 全仓库 UTF-8，无 BOM。
- Rich 在旧版 Windows 控制台按 GBK 编码输出，提示符/装饰字符只用 ASCII（如 `>`），否则 `UnicodeEncodeError`。
- 向导的 API Key 走 `getpass`：管道或重定向输入时在 Windows 会阻塞，需在真实终端运行。

## 配置

- Windows 上 `os.chmod(0o600)` 只影响只读位，配置文件权限保护实际只在 POSIX 生效。
