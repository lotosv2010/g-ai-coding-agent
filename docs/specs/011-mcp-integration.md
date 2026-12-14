# 011 第三方 MCP 接入

## 目标

把任意第三方 MCP 服务接进 Agent，让模型拿到该服务提供的工具，同时收在 `mcps` 层内，
不碰分层与沙盒约束。用户不需要写代码，也不需要设环境变量：

- `gaca mcp add / list / get / remove` 管理服务（读写用户级配置，不连服务），
  `gaca init` 只留启用开关；
- REPL 里 `/mcp` 查看已配置的服务、连接状态与各自的工具；
- 配置沿用 Claude Desktop 的 `mcpServers` 结构，stdio（`command`/`args`）与
  remote（`url`/`headers`）都能用。

```json
{
  "mcpServers": {
    "playwright": { "command": "npx", "args": ["-y", "@playwright/mcp@latest"] }
  }
}
```

| 能力 | 落点 |
| --- | --- |
| 配置项 | `Settings.mcp_enabled`（默认 `False`）、`Settings.mcp_servers`（默认 `{}`） |
| 接入实现 | `mcps/client.py::load_mcp_tools()` → `McpToolHandle` |
| 配置校验 | `mcps/client.py::check_mcp_server()`，`gaca mcp` 与向导共用 |
| 服务管理 | `cli/mcp.py`（`add` / `list` / `get` / `remove` / `help`），见 `012-mcp-cli.md` |
| 向导入口 | `cli/wizard.py::_edit_mcp()`，只剩启用开关；首启 `_full_flow` 末尾调用 |
| 状态查询 | `/mcp` → `cli/render.py::print_mcp_status()` |
| 工具注入 | `agents/build_agent(mcp_tools=...)`，启用时追加 MCP 系统提示段 |
| 生命周期 | `cli/run_repl` 预取一次 → `_Session` 持有 → 进程退出 `aclose()` |
| 中断兜底 | `mcp_elicitation` 自动拒绝，不让 REPL 静默挂在中断上 |

## 决策

| 决策点 | 选择 | 原因 |
| --- | --- | --- |
| 配置入口 | `gaca mcp` 命令 + `gaca init` 的开关 + `~/.gaca/config.json` | 增删改要能脚本化，开关留在向导里；不引入第三套配置流程 |
| 环境变量方式 | 不作为推荐入口 | `GAI_MCP_*` 仍能被 `BaseSettings` 读到，但文档与向导只讲配置文件；多服务 JSON 塞进单行环境变量不可维护 |
| 主开关 | 默认关闭 | 首次启用会拉起子进程（如 npx 下载浏览器），默认关才不拖慢普通会话 |
| 配置来源 | 只读 `Settings`，不读 `.mcp.json` | 与 `005` 的环境变量 + 配置文件体系一致，少一条解析路径 |
| 键名兼容 | `store._read_json` 顶层 `mcpServers` → `mcp_servers` | 用户粘贴的是 camelCase；只归一化顶层，内部键保持 fastmcp 原样 |
| 不用 `validation_alias` | 放在读取出口 | pydantic 别名会污染 `save_config` 的写回格式（会写出 `mcpServers`） |
| 服务配置结构 | 原样保存用户 dict | `MCPConfig.to_dict()` 会注入 `transport` 等默认字段，往返会污染配置；只用 `from_dict` 校验 |
| 校验先行 | `check_mcp_server` 自查 `command` / `url` | fastmcp 对缺字段、类型错误统一报 `At least one of 'tools'…`，用户看不懂 |
| MCP 客户端 | `fastmcp.Client` + `MCPConfigTransport` | 裸字符串 target 只接受 http/https，Windows 路径 `C:\...` 会被 scheme 校验拒绝 |
| 协议模式 | `mode="legacy"` | 第三方托管 MCP 不 legacy 会卡协议协商（`docs/pitfalls.md:85`） |
| 转 LangChain 工具 | `langchain.mcp.MCPAdapter` | 不是 `langchain-mcp-adapters`（`docs/pitfalls.md:86`） |
| 失败处理 | 任何异常软着陆成 `McpToolHandle(error=...)` | 命令缺失、下载失败、服务崩溃都只降级成「无工具 + 提示」，会话照常 |
| 生命周期 | 预取一次、`/model` 复用、退出关闭 | 每次重建都拉新进程太慢；Windows 不关会残留孤儿进程 |
| stdio 服务 cwd | 未配置 `cwd` 时缺省为 `<state_dir>/mcp/<服务名>/`，目录自动创建 | 子进程否则继承启动目录，浏览器 profile、`.playwright-mcp` 之类会污染用户目录；显式配置的 `cwd` 优先 |
| 审批 | 不把 MCP 工具加进 `interrupt_on` | 第三方工具不落工作区，风险面小于 `execute`；主开关默认关即是边界 |
| 服务端索输入 | `mcp_elicitation` 自动拒绝 | `pending_approvals()` 对它返回空，不兜底会静默挂起 |
| Esc 语义 | 向导里回到上一级，不取消整场 init | 用户只是想退出子菜单，不该丢掉已填的模型配置 |

## 分层

```
config ← mcps ← agents ← cli
```

- `mcps/` 只依赖 `config`；`langchain.mcp` / `fastmcp` 的 import 全部收在函数体内，
  且 beta 模块的 import 必须写在 `suppress_langchain_beta_warning()` 的 `with` 块里
  （contextvar 出了块就失效）。
- `agents/` 只收 `Sequence[BaseTool]`，不认识 MCP；`mcp=bool(mcp_tools)` 只决定是否
  追加提示段（在 `format()` 之后拼接，避免模板里的 `{` 炸掉）。
- `cli/` 用 `McpToolHandle` 拿工具与错误说明，不 import `fastmcp` / `langchain.mcp`；
  向导只调 `check_mcp_server` 做校验，不建连接。
- 预取是异步、`build_agent` 是同步：CLI 先 `await load_mcp_tools(settings)`，
  再把 `mcp.tools` 传进 `build_agent`。

## 后端

`mcps/client.py`：

```python
@dataclass(slots=True)
class McpToolHandle:
    tools: list[BaseTool] = field(default_factory=list)
    servers: tuple[str, ...] = ()
    tool_names: dict[str, tuple[str, ...]] = field(default_factory=dict)   # 服务名 → 工具名，供 /mcp 展示
    failed: dict[str, str] = field(default_factory=dict)                   # 服务名 → 连接失败原因
    error: str | None = None
    @property
    def failure_note(self) -> str             # 失败服务与原因拼成一句话
    async def aclose(self) -> None            # 幂等，异常吞掉

def check_mcp_server(name: str, server: dict[str, Any]) -> str | None
async def load_mcp_tools(settings: Settings) -> McpToolHandle
```

连接链路：

```python
config = MCPConfig.from_dict({"mcpServers": servers})
client = Client(MCPConfigTransport(config), mode="legacy", timeout=300)
adapter = MCPAdapter(client)
tools = await adapter.list_tools()
```

- 空 `mcpServers` 在 `MCPConfigTransport` 里抛 `ValueError`；这里提前判空并给出可读错误。
- 单 server 时工具名无前缀；多 server 时 `MCPConfigTransport` 会加 `{server}_{tool}` 前缀，
  `_group_tools()` 按「最长服务名优先」把工具归回各自服务，供 `/mcp` 分组展示。
- 关闭走 `await adapter.__aexit__(None, None, None)`（转发给内部的 `ClientGroup`），
  没有 `client.close()` 这种写法。
- 工具脱离 adapter 上下文仍可调用，所以预取后到进程退出之间不需要保持上下文。
- 连接前把 `fastmcp.server.providers.proxy` 的 logger 提到 WARNING：多服务合成时它对每个
  后端打一条「Proxy detected connected client…」INFO，是噪音；失败仍以异常返回。
- 单个后端连不上时 `MCPConfigTransport` 只跳过并打一条带完整 traceback 的 warning。
  `mcps/client.py` 在连接期间给 `fastmcp.client.transports.config` 挂
  `_ConnectFailureCollector`：拦下记录，把「服务名 → 最内层异常文案」收进
  `McpToolHandle.failed`。REPL 启动时用 `failure_note` 打一行「连接失败，已跳过」，
  `/mcp` 在对应服务下显示原因。全部后端都连不上时不抛错，只是工具数为 0、`failed`
  列出全部服务；`error` 只在配置解析 / import 等启动期异常时出现，里面也带上明细。
- 瞬时失败自动重连：`@latest` 每次启动都要访问 npm registry，内网源抖动或冷缓存首发
  下载会让子进程在 `initialize` 之前退出，重连一次通常就好。判定只认
  `Connection closed` 开头的文案（`_is_transient`），最多 3 轮、退避 1s / 2s；
  「整连抛异常」与「个别后端失败、其余照常返回」两条路径都会重试，重连前先关掉上一轮
  adapter，不留孤儿进程。配置错误（`Client failed to connect: [WinError 2]`）不重试。
- SDK 的错误文案不带排查方向：`Connection closed` 与 `Server returned an error response`
  这两种在原文后追加一句提示（`mcps/client.py::_REASON_HINTS`；`Connection closed` 的
  提示说明 `@latest` 每次启动要访问 registry、代理变量不在 stdio 继承白名单里），
  启动提示与 `/mcp` 同时生效；其余文案原样保留。

## 向导

`gaca init` 只负责**开关**，服务增减交给 `gaca mcp`：

| 场景 | 路径 |
| --- | --- |
| 首次 `gaca init` | `_full_flow` 走完模型源 / 地址 / 凭证 / 模型后调 `_edit_mcp` |
| 已配置后 `gaca init` | 编辑菜单第 6 项「MCP 工具」，文案指向 `gaca mcp` |

`_edit_mcp` 行为：

- 没有服务：打印一行提示「用 `gaca mcp add <名称> <命令或地址>` 添加」，不改配置。
- 有服务：`Confirm.ask` 写 `mcp_enabled`（关闭时显式写 `False`，不会被 `exclude_none` 吞掉），
  再提示增删改用 `gaca mcp`。
- 写回走 `cli/mcp.py::with_mcp_servers()`，只替换 `mcp_servers`（和可选的开关），其余字段
  `model_dump` 原样带过。

## CLI 管理

`gaca mcp`（`cli/mcp.py`）只读写用户级 `~/.gaca/config.json`，**不连接服务**；
完整命令表、transport 推断与验收见 `012-mcp-cli.md`。

| 命令 | 行为 |
| --- | --- |
| `gaca mcp add <name> <commandOrUrl> [args...]` | 写用户级配置并自动 `mcp_enabled=true`；重名 / 名称非法直接报错 |
| `gaca mcp list` | 表格列出名称 / 类型 / 目标 / 启用状态 |
| `gaca mcp get <name>` | 打印该服务的原始配置 dict |
| `gaca mcp remove <name>` | 删除；删空时把 `mcp_enabled` 置 `false` 并提示 |
| `gaca mcp help [command]` | 命令组帮助或单个子命令帮助 |

- 校验复用 `check_mcp_server`（含名称字符集 `^[a-zA-Z0-9][a-zA-Z0-9_.-]*$`）。
- 写盘走 `save_config`（原子写 + 0600）。
- 项目级 `.gaca/config.json` 会整键覆盖用户级，命令执行后检测到项目级定义了
  `mcpServers` / `mcpEnabled` 时打一行提示。

## 配置

配置文件（`~/.gaca/config.json`，项目级 `.gaca/config.json` 可覆盖）：

| 项 | 默认 | 说明 |
| --- | --- | --- |
| `mcp_enabled` | `false` | 主开关；顶层也接受 `mcpEnabled` |
| `mcp_servers` | `{}` | 服务表；顶层也接受 `mcpServers` |
| `<name>.command` | — | stdio：启动命令，如 `npx` |
| `<name>.args` | — | stdio：参数数组，如 `["-y", "@playwright/mcp@latest"]` |
| `<name>.env` | — | stdio：**替换**而非合并进程环境；代理变量要显式写 |
| `<name>.cwd` / `<name>.timeout`（毫秒） | — | stdio：透传给 fastmcp |
| `<name>.url` | — | remote：服务地址，如 `https://host/mcp` |
| `<name>.headers` | — | remote：请求头，如鉴权 token |

`command` 与 `url` 至少配一个；两个都写时 fastmcp 按自身规则处理，向导不拦。
配置文件仍是顶层整键覆盖（`005`）：项目级要覆盖用户级，就把整张 `mcp_servers` 写全。
示例统一用 `@latest`：`@latest` 每次启动都要访问 npm registry 解析版本，内网源抖动或冷缓存
首发下载时子进程会在 `initialize` 前退出，`mcps/client.py` 已对这类瞬时故障自动重连（见
`docs/pitfalls.md`），不需要为此钉死版本号。

## 安全边界

- 主开关默认关，只有配置里显式开启才会拉起子进程；关闭时零子进程、零工具。
- 第三方服务的工具名由服务自身决定，不做前缀改名（多服务时由 `MCPConfigTransport`
  统一加 `{server}_` 前缀）；向导只限制**服务名**字符集。
- MCP 工具不在 `interrupt_on` 里，运行时不会逐次审批——这是有意的取舍，主开关即边界；
  需要更严时关闭开关即可。
- 截图 / 下载等落盘路径由各服务自己的参数决定（如 Playwright 的 `--output-dir`），
  `mcps` 层不介入，也不保证落在 `RuntimePaths.workspace_root` 内；不要在全局开启
  会写工作区外路径的服务而不检查其参数。

## 中断

- `mcp_elicitation` 的形状是 `{type, tool_name, requests}`，**没有** `action_requests`，
  所以 `pending_approvals()` 对它返回空。
- `agents/approval.py` 提供 `pending_elicitations()` / `decline_elicitations()`：
  后者按 `requests` 的每个 key 补 `{"action": "decline"}`——`_build_responses` 要求覆盖
  全部 key，缺一个就 `ValueError`。
- `cli/repl.py::_consume` 在审批为空时检测 elicitation：打印「已自动拒绝」并用
  `Command(resume={"responses": ...})` 继续，绝不静默挂起。
- 普通审批的 `ApprovalRequest` 摘要从「`args["command"]`」扩展为按
  `command → url → element → ref → text → selector → path` 取首个字符串，MCP 工具才有提示行。

## 验收

1. 不配置 MCP：`mcp_enabled is False`、`mcp_servers == {}`，启动不拉起任何子进程，`/mcp` 显示「未启用」。
2. `gaca mcp add` 写入服务后配置里出现该服务原始 dict（无 `transport` 等注入字段）与
   `mcp_enabled: true`；`gaca init` 走完后只保留开关，不再询问增删改。
3. `gaca init` 编辑菜单第 6 项进入 MCP：只有开关；无服务时给出 `gaca mcp add` 提示且不改配置。
4. `check_mcp_server` 用例：空名、名称含空格、非 dict、`{}`、`command: 123`、合法 stdio、合法 remote
   分别返回预期文案 / `None`。
5. 配置文件写 `mcpEnabled` / `mcpServers`：`load_file_config()` 读回 `mcp_enabled` / `mcp_servers`。
6. 启用后 `/mcp` 逐服务列出「√ 已连接 · K 个工具」或「× 无工具」，附工具名与总数。
7. 命令不存在 / 服务连不上：不再打印 traceback，只打一行「MCP 服务连接失败，已跳过：<服务（原因）>」，
   会话仍可正常对话；`/mcp` 在对应服务下显示「× 无工具 · 原因」。瞬时 `Connection closed`
   自动重连至多 3 次（1s / 2s 退避），配置错误（`[WinError 2]`）不重试。
8. `/model` 切换模型后子进程 PID 不变（工具复用，不重连）。
9. 退出 REPL 后无残留 MCP 子进程。
10. `mcp_elicitation` 中断：打印提示并自动拒绝，图从暂停处继续。
