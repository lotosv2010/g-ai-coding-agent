# 005 CLI 与配置

## 目标

产品形态为 Claude Code 式 CLI：安装后终端执行 `gaca` 启动。首次运行走向导完成配置，
之后直接进入交互式 REPL；会话中可用 `/model` 切换模型。本规格定义配置分层与 CLI 入口行为。

## 命令

| 命令 | 行为 |
| --- | --- |
| `gaca` | 未配置时先走向导；已配置时开新会话进入 REPL（接回历史用 `/resume`） |
| `gaca --model <别名或 provider:model>` | 以指定模型进入 REPL |
| `gaca --workspace <目录>` / `-w` | 把该目录作为项目根与工作区（不再追加 `workspace/`）；缺省工作区是 `<状态目录>/workspace`，启动目录不写入 |
| `gaca --trace` | 开启 LangChain 调用追踪（`langchain_core` 回调打点）进入 REPL |
| `gaca init` | 编辑用户级配置：已配置时进入编辑菜单，未配置时走完整向导 |
| `gaca init --reset` | 忽略已有配置，从零走完整向导并覆盖 |
| `gaca mcp add/list/get/remove/help` | 管理第三方 MCP 服务（读写用户级 `~/.gaca/config.json`，不连接服务） |
| `gaca version` | 打印包版本 |

路径推导（项目根 / 工作区 / 状态目录 / 会话库 / 两层记忆）由 `config/layout.py` 统一完成，
详见 `docs/specs/009-directory-layout.md`。CLI 在 `_prepare()` 里先 `set_project_root()` 再
`get_settings.cache_clear()`，保证项目级配置跟随 `--workspace`。

入口在 `cli/main.py`，`[project.scripts]` 的 key 为 `gaca`。

## 配置分层

| 优先级 | 来源 | 位置 |
| --- | --- | --- |
| 1（高） | 初始化实参 | 代码内构造 `Settings(...)` |
| 2 | 环境变量 `GAI_*` | 进程环境 |
| 3 | 配置文件 | 项目级 `.gaca/config.json` 覆盖用户级 `~/.gaca/config.json` |
| 4（低） | 代码默认值 | `Settings` 字段默认值 |

- 环境变量放在配置文件之前，便于 CI 与临时覆盖；日常配置由向导写入配置文件，不读 `.env`。
- 字典字段（`models` / `role_models`）跨来源深合并，同名键按优先级取值。
- 项目级按顶层键覆盖用户级；值为 `null` 视为未设置，不覆盖。
- 项目级配置文件跟随**项目根**：默认为进程当前目录，`--workspace` 时是该目录，
  由 `set_project_root()` 决定，不随 `Path.cwd()` 变化。

### 路径相关字段

| 字段 | 环境变量 | 语义 |
| --- | --- | --- |
| `workspace_dir` | `GAI_WORKSPACE_DIR` | 工作区根；缺省为 `<状态目录>/workspace`（启动目录不写入），配置后按项目根解析（可指向子目录）；`-w` 优先 |
| `state_dir` | `GAI_STATE_DIR` | 项目状态目录（会话库、项目记忆）；缺省 `~/.gaca/projects/<项目 key>/` |
| `session_db` | `GAI_SESSION_DB` | 会话库；缺省 `<state_dir>/sessions.db`，相对路径按项目根，`:memory:` 走内存库 |

这三项都可写进配置文件，但日常无需设置，默认值已把系统状态与工作区彻底分开。

### 配置文件结构

`config/models.py::GacaConfig`，字段名与 `Settings` 一一对应：

```json
{
  "provider": "openai",
  "model": "gpt-4o",
  "models": {"gpt-4o": "gpt-4o"},
  "role_models": {},
  "providers": {},
  "openai_api_key": "sk-...",
  "openai_base_url": null,
  "anthropic_api_key": null,
  "deepseek_api_key": null,
  "deepseek_base_url": "https://api.deepseek.com/v1",
  "thinking_budget_tokens": null,
  "debug": false
}
```

- `thinking_budget_tokens`：Anthropic 协议模型的扩展思考预算（token），留空不请求思考；
  低于 1024 按 1024 处理，`max_tokens` 会自动抬高到预算之上。OpenAI 兼容的推理模型
  不读这一项，思考增量由供应商自行返回。

- `providers`：自定义模型源表（名称 → `protocol` / `base_url` / `api_key`），内置模型源不写入。
- 写入省略 `null` 字段；采用「临时文件 + `os.replace`」原子替换。
- POSIX 下权限收紧到 `0600`；Windows 上 `chmod` 语义有限，见 `docs/pitfalls.md`。
- `store.is_configured()`：默认 provider 已有凭证即视为已配置（内置查对应 `*_api_key`，自定义查 `providers[name].api_key`）。

## 向导

`cli/wizard.py::run_wizard()`，按已有配置分两种流程。

### 完整向导（未配置或 `--reset`）

依次询问：

1. 模型源：菜单预置 `deepseek` / `openai` / `anthropic`，末项「其他（手动输入）」
   - 选「其他」时依次输入模型源名称（小写字母/数字开头，允许 `_ . -`，不能与内置重名）、
     兼容协议（OpenAI / Anthropic）与必填的 API 地址
2. API 地址（仅 `openai` / `deepseek` 内置项；留空使用各自默认地址；自定义源必填）
3. API Key（`getpass`，不回显；已有值时回车沿用）
4. 模型：按模型源给出预设列表，末项「其他」手动输入模型名（自定义源直接输入）；
   手动输入时支持一次填多个模型（逗号/顿号/空白分隔，重复名自动去重），
   填写多个后再从其中选一个作为默认模型
5. 预览并确认 → 写 `~/.gaca/config.json`

### 编辑模式（已有配置时的默认行为）

不重走全流程，先列出当前值，只改选中的一项：

| 菜单项 | 说明 |
| --- | --- |
| 模型源：`<当前>` | 切换模型源；自定义源会作为首项插入，并在切换后询问地址/凭证/模型 |
| API 地址：`<当前>` | 内置 `anthropic` 为官方地址，提示不可改；`openai` / `deepseek` 留空回落默认 |
| API Key：`<掩码>` | 回车沿用已保存的值 |
| 默认模型：`<当前>` | 按当前模型源的预设重新选择或手动输入 |
| 调试模式：`<开/关>` | 开启后 langgraph 会向 stdout 打印每步原始 updates/values；改后需重启会话 |
| 完成并保存 | 写回配置，未改动的字段原样保留 |
| 重新配置全部 | 丢弃当前值，转完整向导 |

- 修改 API 地址 / API Key 只影响当前模型源，其他模型源的凭证不动。
- 自定义模型源的凭证写入 `providers[name]`，内置模型源仍写 `<provider>_api_key`。
- 已存在的自定义源再次输入同名时会回填地址/凭证，可回车沿用；编辑菜单首项直接复用当前自定义源。
- 任何一步未选择或输入为空都不退出，只提示必填并重新询问。
- 预设模型写在 `PRESET_MODELS`，新增模型源时同步补一张列表。
- 选中的模型写进 `models` 别名表（`{名称: 名称}`），与 `llm.resolve_model()` 兼容；已有别名保留。

## REPL

`cli/repl.py::run_repl()`，会话记忆细节见 `docs/specs/006-session-memory.md`：

- 输入文本 → 经 `agents.build_agent()` 装配的图 `astream`，用 `stream_mode=["messages", "tools"]`
  同时渲染模型流式输出与工具调用提示；历史由 LangGraph checkpointer 持久化，退出后可续接。
- 流式渲染：思考增量（Anthropic 的 `thinking` 块 / OpenAI 兼容的 `reasoning_content`）
  以灰色即时输出；正式回答按行渲染，普通段落凑齐换行即出，代码围栏、表格与列表成组
  渲染，兼顾首字延迟与 Markdown 样式（见 `cli/render.py`）。
- 启动时打印欢迎面板：当前模型、会话 id、**工作区真实路径**与**状态目录**，
  避免「从哪个目录启动、状态落在哪里」的歧义。
- 启动一律开新会话：先从 `available_models()` 解析模型，不经历史会话；接回历史用 `/resume`
  显式选择。若所选会话上次在生成中途被杀，先续接未完成的那一轮。
- 启动时先起 spinner 再延迟导入 `cli.repl`（deepagents 与供应商 SDK 导入要数秒）；
  等待模型回复与执行工具时同样显示 spinner（非 TTY 下自动关闭）。
- 请求失败时**不终止会话**，下一轮从本轮开始前的检查点分叉，失败那轮不进入后续上下文。
- 斜杠命令（`cli/commands.py`）；只输入 `/` 时弹出命令菜单（`cli/select.py`，方向键选择）：

| 命令 | 行为 |
| --- | --- |
| `/model` | 方向键在配置中的模型别名间选择，回车切换 |
| `/model <名称>` | 按名称重新 `build_agent(name)` 切换模型；复用同一 checkpointer 连接，`thread_id` 与历史保留 |
| `/new` | 新建会话（`uuid7` 作 thread id），当前会话保留，可稍后用 `/resume` 切回 |
| `/resume` | 按最近使用排序列出历史会话并切换；非 TTY 下退化为编号输入 |
| `/memory` | 列出两层记忆文件的字符数、预算与截断状态，并给出全局 / 项目记忆目录 |
| `/help` | 显示帮助 |
| `/exit`、`/quit` | 退出 |

## 边界

- 分层：`cli → agents → llm / config`，不反向依赖；`cli/` 不直接 import `deepagents`。
- 暂不支持：动态拉取网关模型列表、向导校验连通性。

## 相关文件

```
config/{__init__,paths,layout,models,store,settings}.py
llm/__init__.py
agents/{assembly,sessions,memory,__init__}.py
cli/{main,wizard,repl,commands,render,select,terminal,trace}.py
cli/mcp.py                         # gaca mcp 命令组（add / list / get / remove / help）
config/defaults.py                 # 默认值常量（镜像、地址、超时、审批策略）
```
