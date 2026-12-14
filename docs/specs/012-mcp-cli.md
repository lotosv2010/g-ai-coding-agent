# 012 `gaca mcp` 命令组

## 目标

把第三方 MCP 服务的增删查从 `gaca init` 的多级向导里拆出来，做成可脚本化的命令组，
形态参照 Claude Code 的 `claude mcp`。基础版只处理**用户级配置**：

- 命令：`add` / `list` / `get` / `remove` / `help`；
- 只读用户级 `~/.gaca/config.json`，不连接服务、不探测握手；
- 连接状态与工具列表仍在会话里用 `/mcp` 看（见 `011-mcp-integration.md`）。

## 命令

| 命令 | 行为 | 退出码 |
| --- | --- | --- |
| `gaca mcp add <name> <commandOrUrl> [args...]` | 新增服务；成功后自动把 `mcp_enabled` 置 `true` | 0 / 1 |
| `gaca mcp list` | 表格：名称 / 类型 / 目标 / 状态；空表时提示 `gaca mcp add` | 0 |
| `gaca mcp get <name>` | `console.print_json` 打印服务配置 dict（敏感值已遮罩），附启用状态 | 0 / 1 |
| `gaca mcp remove <name>` | 删除；删空时自动 `mcp_enabled=false` 并提示 | 0 / 1 |
| `gaca mcp help [command]` | 无参打印命令组帮助；带参打印该子命令帮助 | 0 / 1 |

`gaca mcp` 不带子命令时打印帮助（`no_args_is_help=True`）。每个子命令都单独带
`context_settings=HELP_OPTS`（`-h` / `--help`）——Typer 的 `context_settings` 不向子命令下传。

命令组的帮助末尾附用法示例（`cli/mcp.py::EXAMPLES`，通过 `typer.Typer(epilog=...)` 渲染在
Commands 面板之后），覆盖远程服务、请求头、本地进程注入环境变量、显式 `-t` 四种形态。
示例里不用方括号——Typer 默认 `rich_markup_mode="rich"`，会把 `[...]` 当标记吞掉。

错误一律 `print_error` + `typer.Exit(1)`，不打印堆栈。

## `add` 的选项

| 选项 | 适用 | 落点 |
| --- | --- | --- |
| `-t/--transport stdio\|http\|sse` | 通用 | 只对 `sse` 写 `transport` 字段；`http` 交给 fastmcp 按地址推断 |
| `-e/--env K=V`（可重复） | stdio | `env` |
| `-H/--header K=V \| K: V`（可重复） | http / sse | `headers` |
| `--cwd <目录>` | stdio | `cwd` |

transport 推断：

- 未给 `-t`：`commandOrUrl` 以 `http://` / `https://` 开头 → 远程（写 `url`），否则本地进程（写 `command`）。
- 显式 `-t stdio` 但地址是 http(s)://、给 `-t stdio` 却带 `-H`、给远程却带 `-e` / `--cwd` / 位置参数，
  均直接报错，不静默丢弃。

`K=V` / `K: V` 解析：按**最先出现的** `=` 或 `:` 切分（`-H` 两种都收，对齐 HTTP 头写法与
帮助里的示例），键为空或两种分隔符都没有则报错；重复键后者覆盖前者。
值里的另一种分隔符不参与切分——`Authorization: Bearer a=b` 的值是 `Bearer a=b`，
`URL=http://x` 的值是 `http://x`。需要多个变量就重复选项。

名称校验复用 `mcps/client.py::check_mcp_server()`：非空、字符集 `^[a-zA-Z0-9][a-zA-Z0-9_.-]*$`、
结构合法（stdio 有 `command`、remote 有 `url`）。重名不覆盖，提示先 `remove`。

## 用户级与项目级

- 命令只读写用户级 `~/.gaca/config.json`（原子写 + 0600）。
- 项目级 `.gaca/config.json` 在 `005` 里按**顶层整键覆盖**，所以项目级一旦定义了
  `mcpServers` / `mcpEnabled`，用户级的改动对该项目不生效。
- 检测到项目级定义了 MCP 时，`add` / `remove` / `list` / `get` 末尾打一行提示，
  说明「实际生效值以项目级为准」；项目级解析失败也给出提示，而不是假装成功。
- 项目根跟随 `gaca -w DIR`：根回调在分派子命令前先 `set_project_root()`。

## 写回

`cli/mcp.py::with_mcp_servers(cfg, servers, *, enable=None)`：

```python
data = cfg.model_dump(exclude_none=True)
data["mcp_servers"] = servers
if enable is not None:
    data["mcp_enabled"] = enable
return GacaConfig.model_validate(data)
```

- 只替换 `mcp_servers`（和可选的开关），模型源、凭证等其他字段原样带过。
- `init` 的开关也走同一个函数，避免两套写回逻辑。
- 服务 dict 原样保存（不注入 `transport` 等默认字段），校验只用 `from_dict`。

## 分层

```
config ← mcps ← cli
```

- `cli/mcp.py` 只 import `config`（`load_scope_config` / `save_config` / `project_config_path`）与
  `mcps.check_mcp_server`，不 import `fastmcp` / `langchain.mcp` / `agents`。
- 列表渲染在 `cli/render.py::print_mcp_servers()`，与 `print_models` 同款 `Table(box=None)`。

## 边界

- `list` 不联网、不拉起子进程：它只读配置；「是否连得上」由会话里的 `/mcp` 回答。
- `list` / `get` 的输出经 `cli/redact.py` 遮罩：`apiKey` / `accessKey` / `token` /
  `secret` / `password` / `authorization` / `credential` 类键、`Authorization` 头的后半段、
  URL 查询串里的敏感参数、命令行参数里的 `KEY=value` 都会保留首尾 4 位（或整体 `***`）。
  完整值以配置文件为准，命令只用于核对结构。
- 不做 `add-from-json` / `add-from-claude-desktop` / `login` / `logout` / `reset-project-choices`：
  粘贴 JSON 的导入需求已由向导移除，需要时直接编辑配置文件。
- 不写项目级配置：要按项目隔离，就手工写 `.gaca/config.json`。
- 不提供服务重命名；改名字 = `remove` + `add`。

## 验收

1. `gaca mcp list`（空）→ 空表提示「还没有配置 MCP 服务」，退出码 0。
2. `gaca mcp add playwright -- npx -y @playwright/mcp@latest` → 写入 `command` / `args`，
   `mcp_enabled: true`，打印路径。
3. `gaca mcp get playwright` → JSON（敏感值遮罩）；`mcp list` 显示类型 `stdio`、目标 `npx …`、已启用。
4. `gaca mcp add sentry https://mcp.sentry.dev/mcp -H "Authorization: Bearer x"` → 写 `url` / `headers`，
   `list` 显示类型 `http`。
5. 重名 `add` → 报错退出 1，原配置不变。
6. 名称含空格 → 报错退出 1。
7. `gaca mcp remove playwright` → 删除；再 `remove sentry` → 删空并提示「MCP 已自动关闭」，
   配置里 `mcp_enabled: false`。
8. `gaca mcp help add` → 打印 `Usage: gaca mcp add [OPTIONS] {name} {target} [args]...`；
   `gaca mcp help nope` → 报错退出 1 并附整组帮助。
9. 项目级定义了 `mcpServers` 时，`gaca -w <dir> mcp list` 末尾打印整键覆盖提示。
10. 配置文件损坏时 `add` / `list` 报错退出 1，不覆盖原文件。

## 相关文件

```
cli/mcp.py          # 命令组与写回
cli/render.py       # print_mcp_servers
mcps/client.py      # check_mcp_server
config/store.py     # load_scope_config / save_config / project_config_path
```
