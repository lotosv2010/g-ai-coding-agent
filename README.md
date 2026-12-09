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
├── llm/           模型接入（keystone / anthropic / openai / deepseek）
├── runtime/       沙盒运行时（Lima 命令封装）
├── tools/         单体工具函数
├── toolkits/      deepagents 的 toolkit 扩展
├── mcps/          MCP 客户端（Agent 侧）
├── servers/       MCP 服务端（独立进程）
├── agents/        智能体装配（create_deep_agent）
├── observability/ 日志、追踪与指标
└── cli/           命令行入口
```

其余目录：

- `.claude/`：Claude Code 协作资产（子 Agent、命令、技能）
- `docs/`：项目要求、架构、路线图、ADR、已知坑
- `docs/specs/`：规格文档，先写规格再写码
- `prompts/`：提示词资产（打包进包的资源，不属 `docs/`）
- `tests/`：测试
- `deploy/`：nginx / openfaas / mysql 部署资产
- `scripts/`：环境初始化脚本
- `workspace/`：运行时唯一可写目录（不入库）

## 开发

```bash
uv sync
uv run gai --help
uv run pytest -q
```

配置模板见 `.env.example`，复制为 `.env` 后填写；不要提交 `.env`。
