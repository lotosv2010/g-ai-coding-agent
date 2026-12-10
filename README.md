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
├── mcps/          MCP 客户端（Agent 侧）
├── servers/       MCP 服务端（独立进程）
├── agents/        智能体装配（create_deep_agent）
└── cli/           命令行入口
```

其中 `runtime/` `tools/` `toolkits/` `mcps/` `servers/` 目前为空占位，尚未有实现。

其余目录：

- `.claude/`：Claude Code 协作资产（子 Agent、命令、技能）
- `docs/`：项目要求、架构、路线图、已知坑
- `docs/specs/`：规格文档，先写规格再写码
- `tests/`：测试
- `deploy/`：nginx / openfaas / mysql 部署资产
- `scripts/`：环境初始化脚本
- `workspace/`：运行时唯一可写目录（不入库）

## 开发

```bash
uv sync
uv run gaca --help
uv run pytest -q
```

配置走首次向导：

- 首次运行 `uv run gaca` 会进入配置向导：模型源从预设（`deepseek` / `openai` / `anthropic`）中选择，不在预设内选「其他」手动输入；模型同样按源给出预设并可手动输入。结果写入 `~/.gaca/config.json`（权限 `0600`）。
- 环境变量 `GAI_*` 优先级最高，供 CI 或临时覆盖；项目级 `.gaca/config.json` 覆盖用户级 `~/.gaca/config.json`。

进入会话后：直接输入问题多轮对话，`/model` 查看并切换模型，`/new` 开新会话，`/sessions` 列出并切换历史会话，`/help` 查看命令，`/exit` 退出。会话历史经 LangGraph checkpointer 存进 `workspace/sessions.db`，重开 `gaca` 自动续接最近一次会话；`gaca --new` 跳过续接；`gaca --trace` 打开 LangChain 调用追踪。不要提交 `~/.gaca/config.json`（含明文 API Key）。
