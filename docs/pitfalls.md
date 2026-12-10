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

- `create_deep_agent(permissions=...)` 与 `FilesystemMiddleware(permissions=...)` 都接受权限参数；
  两边都传且值不相等时才抛 `ValueError`。本项目只在 `create_deep_agent` 一处传，避免重复。
- 自定义沙盒继承 `BaseSandbox`，只需实现 `execute()` / `upload_files()` / `download_files()` / `id`；其余文件操作都由 `execute()` 派生。
- 沙盒后端（实现 `SandboxBackendProtocol`、支持执行）叠加 `permissions` 时，`FilesystemMiddleware._set_permissions()`
  要求所有权限路径都落在 `CompositeBackend` 的路由前缀内，否则直接抛 `NotImplementedError`。默认的会话库
  deny 规则必然触发，因此 P4 **不能「只替换 backend」**：需用 `CompositeBackend` 把受保护路径路由到非执行后端，
  或把权限规则限定在路由前缀内。见 `docs/specs/001-agent-core.md`、`006-session-memory.md`。
- 版本约束（按 `.venv` 内 0.7.46 源码核验；升级前逐条确认）：
  - backend 参数必须传**实例**：工厂函数在 **0.7** 已移除。
  - `FilesystemMiddleware(_permissions=...)` 自 **0.7.31** 弃用、**0.9.0** 移除；当前锁 `<0.8` 安全，升 0.9 前必须改。
  - `create_deep_agent(model=None)` 自 **0.5.3** 弃用、**1.0.0** 移除；本项目始终显式传模型实例，无风险。
  - `BASE_AGENT_PROMPT` 自 **0.7.0** 弃用、**0.9.0** 移除。

## LangGraph / 会话

- `stream_mode=["messages", "tools"]` 时每项是 `(mode, payload)`；`messages` 流里同时有 `ToolMessage`（含子 agent
  的最终结果）、中间件节点输出与收尾重放，必须三重过滤：`isinstance(chunk, AIMessageChunk)` +
  `meta["langgraph_node"] == "model"` + `"|" not in meta["langgraph_checkpoint_ns"]`。
- 每轮末尾会有一条 `content == ""` 的收尾 chunk，不跳过就多一个空行。
- `tools` 流的 `tool-error` 事件**不带** `tool_name`，只能靠 `tool_call_id` 关联 `tool-started` 时记下的名字。
- 失败后 thread 的 head 可能带 `next`（工具调用没执行完）。此时**不能**分叉回 `parent_config`：历史里会留下
  没有结果的工具调用，OpenAI / Anthropic 直接 400。正确做法是 `astream(None, config)` 把挂起节点跑完；
  只有续接本身失败才 fork。
- 不分叉直接从 head 续发，会把上一轮失败的那条 `HumanMessage` 和新的那条一起送给模型。
- `aupdate_state(RemoveMessage(...))` 不能当回滚用：目标检查点没有该消息 id 时抛
  `ValueError: Attempting to delete a message with an ID that doesn't exist`。
- `AsyncSqliteSaver.from_conn_string` 是 `@asynccontextmanager`，没有 `aclose()`；必须用
  `async with` / `AsyncExitStack` 关闭，否则 Windows 上残留 aiosqlite 线程、进程退出挂起。`setup()` 幂等。
- `aiosqlite` 默认 legacy 事务模式，每次写都要显式 `commit()`，否则同进程内查不到。
- saver 绑定创建时的事件循环；`asyncio.run(run_repl())` 只跑一次，不要在里层再 `asyncio.run`。
- `/model` 重建 agent 必须复用同一个 saver；新建 saver 会连接泄漏。
- langchain-core 1.9 起 `RunnableWithMessageHistory` / `BaseChatMessageHistory` 标记弃用（2.0 移除），
  `FileChatMessageHistory` 所在的 `langchain-community` 已 sunset，不要再引入。
- `FilesystemBackend(virtual_mode=True)` 把 `/` 当工作区根：`..` 抛 `ValueError: Path traversal not allowed`，
  `/etc/passwd` 这类绝对路径被映射进工作区而读不到宿主文件；`virtual_mode=False` 则形同全盘放开。
- `FilesystemBackend` 不实现 `SandboxBackendProtocol`，`execute` 工具仍会出现在工具列表里，
  调用时返回 `Execution not available`。
- `FilesystemPermission` 的 deny 规则里，首段含通配符的路径（如 `/sessions.db*`）会被
  `_wildcard_delete_overlap` 视为「可匹配任意位置」，从而拦掉**所有**目录递归删除。
  需要保护单个文件时列精确文件名，不要用通配符。
- 写假模型做离线验证时，`AIMessage` 的 `id` 必须每轮唯一。`add_messages` 按 id 覆盖而非追加，
  固定 id 会让历史里每条 AI 回复都被新回复替换（表现为「状态里只有一条 AI 消息、条数不增长」）。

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
- `Settings` 未配置 `env_file`，仓库根的 `.env` **不会被读取**（`docs/specs/005-cli-and-config.md` 亦如此说明）。
  不要依赖 `.env`；配置走 `GAI_*` 环境变量或 `~/.gaca/config.json` / `.gaca/config.json`。
