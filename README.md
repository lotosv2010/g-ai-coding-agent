# g-ai-coding-agent

AI 编程智能体：本地编码 + 沙盒运行 + 持续部署。

项目要求见 [`docs/requirements.md`](docs/requirements.md)，架构见 [`docs/architecture.md`](docs/architecture.md)，进度见 [`docs/roadmap.md`](docs/roadmap.md)。

## 三个阶段

| 阶段 | 目标 | 载体 |
| --- | --- | --- |
| AI 辅助编程 | 智能体完成本地前后端开发 | `agents/` + `toolkits/` |
| AI 代码运行 | 在沙盒中执行代码并回收结果 | `runtime/` + `servers/` |
| AI 持续集成 | 把项目部署到虚拟机上 | `deploy/` + FaaS MCP |

## 目录

```
src/g_ai_coding_agent/
├── config/        配置与 provider 注册表
├── llm/           模型接入（anthropic / openai / deepseek）
├── runtime/       沙盒运行时（Lima 命令封装）
├── tools/         单体工具函数
├── toolkits/      预留：自定义工具集（当前为空）
├── rag/           百炼知识库共享库（检索 + 管理客户端）
├── mcps/          MCP 客户端（Agent 侧）
├── servers/       MCP 服务端（独立进程，当前有 rag）
├── agents/        智能体装配（create_deep_agent）
└── cli/           命令行入口
```

其中 `toolkits/` 目前为空占位，尚未有实现。

其余目录：

- `.claude/`：Claude Code 协作资产（子 Agent、命令、技能）
- `docs/`：项目要求、架构、路线图、已知坑
- `docs/specs/`：规格文档，先写规格再写码
- `tests/`：测试
- `deploy/`：nginx / openfaas / mysql 部署资产
- `scripts/`：环境初始化脚本
- `workspace/`：历史遗留目录（已不入库）；现在缺省工作区在 `~/.gaca/projects/<key>/workspace`，启动目录不再写入
- `~/.gaca/`：全局系统目录——用户级配置、全局记忆 `memory/`、按项目隔离的会话库、项目记忆、缺省工作区与 MCP 工作目录 `projects/<key>/`；不在仓库内

## 开发

```bash
uv sync
uv run gaca --help
uv run pytest -q
```

安装、配置、运行与断点调试的完整步骤见 [docs/dev-setup.md](docs/dev-setup.md)。

配置走首次向导：

- 首次运行 `uv run gaca` 会进入配置向导：模型源从预设（`deepseek` / `openai` / `anthropic`）中选择，不在预设内选「其他」手动输入；模型同样按源给出预设并可手动输入。结果写入 `~/.gaca/config.json`（权限 `0600`）。
- 环境变量 `GAI_*` 优先级最高，供 CI 或临时覆盖；项目级 `.gaca/config.json` 覆盖用户级 `~/.gaca/config.json`。

进入会话后：直接输入问题多轮对话，输入 `/` 弹出命令菜单；`/model` 方向键选择或切换模型（也支持 `/model <名称>`），`/new` 开新会话，`/resume` 选择并恢复历史会话，`/memory` 查看长期记忆占用，`/help` 查看命令，`/exit` 退出。会话历史经 LangGraph checkpointer 存进 `~/.gaca/projects/<项目 key>/sessions.db`（可用 `GAI_STATE_DIR` / `GAI_SESSION_DB` 覆盖）；启动总是开新会话，要接回历史用 `/resume`；`gaca --trace` 打开 LangChain 调用追踪。缺省工作区在 `~/.gaca/projects/<项目 key>/workspace`，启动目录只用来定位项目、不写任何文件；想直接操作当前项目目录时用 `gaca -w .`（该目录即项目根与工作区）。第三方 MCP 服务用 `gaca mcp add / list / get / remove` 管理（写入用户级配置），会话内用 `/mcp` 查看连接状态。不要提交 `~/.gaca/config.json`（含明文 API Key）。

长期记忆分两层，每次启动注入：全局 `~/.gaca/memory/` 放 `SOUL.md`（语气，只读）与 `USER.md`（用户画像），跨项目复用；项目状态目录 `memory/` 放 `AGENTS.md`（工作规则）、`TOOLS.md`（工具经验）、`MEMORY.md`（长期结论），`notes/YYYY-MM-DD.md` 按天记录过程，启动时注入今天与昨天。文件可直接编辑；用 `GAI_MEMORY_ENABLED=false` 关闭。规格见 `docs/specs/008-memory.md` 与 `docs/specs/009-directory-layout.md`。
