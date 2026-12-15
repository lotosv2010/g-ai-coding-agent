# g-ai-coding-agent

一个跑在终端里的编码智能体：直接读写你的项目、执行命令、检索知识库。

底层用 LangChain / LangGraph / deepagents 装配，模型经统一 provider 注册表接入。

项目要求见 [`docs/requirements.md`](docs/requirements.md)，架构见 [`docs/architecture.md`](docs/architecture.md)，进度见 [`docs/roadmap.md`](docs/roadmap.md)。

## 目录

```
src/g_ai_coding_agent/
├── config/        设置加载、路径解析、配置读写
├── llm/           模型接入（anthropic / openai / deepseek）
├── runtime/       命令执行：host / docker 两个执行器
├── tools/         单体工具函数
├── rag/           百炼知识库共享库（检索 + 管理客户端）
├── mcps/          MCP 客户端（Agent 侧）
├── servers/       MCP 服务端（独立进程，当前有 rag）
├── agents/        智能体装配、记忆、会话、审批、执行后端、技能
├── prompts/       系统提示模板（.md，可被 ~/.gaca/prompts/ 覆盖）
├── skills/        内置技能（<name>/SKILL.md，随包分发）
└── cli/           命令行入口、REPL、斜杠命令
```

其余目录：

- `.claude/`：Claude Code 协作资产（子 Agent、命令）；产品运行时的技能在 `skills/` 与 `~/.gaca/skills/`
- `docs/`：项目要求、架构、路线图、已知坑、开发步骤
- `scripts/`：`check_rag_mcp.py`（RAG MCP 契约检查）、`dev.ps1`
- `tests/`：测试
- `~/.gaca/`：全局系统目录——用户级配置、全局记忆 `memory/`、用户技能 `skills/`、提示词覆盖 `prompts/`、按项目隔离的会话库与状态目录；不在仓库内

## 开发

```bash
uv sync
uv run gaca --help
uv run pytest -q
```

Makefile 只是这些命令的快捷入口：`make sync / test / lint / fmt / verify / build / run / clean`。

安装、配置、运行与断点调试的完整步骤见 [docs/dev-setup.md](docs/dev-setup.md)。

## 配置

首次运行 `uv run gaca` 会进入配置向导：模型源从预设（`deepseek` / `openai` / `anthropic`）中选择，
不在预设内选「其他」手动输入；模型同样按源给出预设并可手动输入。结果写入 `~/.gaca/config.json`（权限 `0600`）。

环境变量 `GAI_*` 优先级最高，供 CI 或临时覆盖；项目级 `.gaca/config.json` 覆盖用户级 `~/.gaca/config.json`。
不要提交 `~/.gaca/config.json`（含明文 API Key）。

## 使用

启动后直接输入问题多轮对话，输入 `/` 弹出命令菜单：

| 命令 | 作用 |
| --- | --- |
| `/model` | 方向键切换模型，或 `/model <名称>` |
| `/new` | 开新会话 |
| `/resume` | 选择并恢复历史会话 |
| `/memory` | 查看长期记忆占用 |
| `/skills` | 查看已加载技能；`/skills reload` 重新读取 |
| `/exec` | 查看执行器与审批模式 |
| `/mcp` | 查看 MCP 连接状态 |
| `/help` | 查看全部命令 |
| `/exit` | 退出 |

会话历史经 LangGraph checkpointer 存进 `~/.gaca/projects/<项目 key>/sessions.db`
（可用 `GAI_STATE_DIR` / `GAI_SESSION_DB` 覆盖）；启动总是开新会话，要接回历史用 `/resume`；
`gaca --trace` 打开 LangChain 调用追踪。

**缺省工作区是启动目录**：在哪个项目目录里跑 `gaca`，就操作哪个目录。
用 `gaca -w <path>` 指定别处；用 `GAI_WORKSPACE_DIR` 同理。

### 命令执行

| 值 | 行为 |
| --- | --- |
| `GAI_EXECUTOR=auto`（默认） | 解析成 `host` |
| `GAI_EXECUTOR=host` | 直接在工作区跑命令，流式回显 |
| `GAI_EXECUTOR=docker` | 每次 `docker run --rm`，bind mount 工作区 |
| `GAI_EXECUTOR=off` | 不装配 `execute` 工具，只能读写文件 |

危险命令在真正执行前弹审批。

### 技能

技能是「按需加载的方法与红线」：系统提示里只出现名称与描述，模型判断任务命中后
再 `read_file` 读 `SKILL.md` 全文。三个来源，同名后者覆盖前者：

| 来源 | 目录 |
| --- | --- |
| 内置 | 包内 `skills/<name>/SKILL.md` |
| 用户 | `~/.gaca/skills/<name>/SKILL.md` |
| 项目 | `<项目根>/.gaca/skills/<name>/SKILL.md` |

新建技能就是在对应目录下建 `<name>/SKILL.md`，开头写 YAML frontmatter（`name` / `description`）。
技能列表按会话缓存，新建或改动后用 `/skills reload` 生效。注意 `description` 若含英文冒号加空格，
必须用引号包起来，否则 YAML 解析失败、技能被静默跳过。

### 长期记忆

分两层，每次启动注入：全局 `~/.gaca/memory/` 放 `SOUL.md`（语气，只读）与 `USER.md`（用户画像），
跨项目复用；项目状态目录 `memory/` 放 `AGENTS.md`（工作规则）、`TOOLS.md`（工具经验）、
`MEMORY.md`（长期结论），`notes/YYYY-MM-DD.md` 按天记录过程，启动时注入今天与昨天。
文件可直接编辑；用 `GAI_MEMORY_ENABLED=false` 关闭。

### MCP

第三方 MCP 服务用 `gaca mcp add / list / get / remove` 管理（写入用户级配置）。
内置的知识库服务由 `GAI_RAG_ENABLED=true` 启用，管理侧用 `gaca kb`。

## 容器

把 gaca 本身装进镜像运行，工作区挂宿主目录：

```bash
docker compose run --rm gaca            # 交互式 REPL
docker compose run --rm gaca --version  # 单条命令
WORKSPACE=/path/to/project docker compose run --rm gaca
```

容器内默认 `GAI_EXECUTOR=host`（命令在 gaca 容器里执行）。要用 `docker` 执行器（Docker-out-of-Docker，
需要挂宿主 `docker.sock`、接受等同 root 的权限风险）走单独的一档：

```bash
docker compose run --rm gaca-docker-exec
```

API Key 只从运行时注入（`env_file: .env`），绝不进镜像。
