# 路线图

单主线（CLI 编码智能体）的分阶段推进。每阶段结束都能跑起来。

| 阶段 | 内容 | 状态 |
| --- | --- | --- |
| P0 | 仓库骨架：`pyproject.toml`、分层目录、`config/` 设置与路径解析 | 已完成 |
| P1 | 模型接入：provider 注册表、别名、按角色取模型（`llm/`） | 已完成 |
| P2 | 智能体装配：`create_deep_agent`、会话 checkpointer、HITL 审批、REPL 与 `/` 命令 | 已完成 |
| P3 | 记忆：会话历史、按天笔记、全局 / 项目长期记忆注入 | 已完成 |
| P4 | 命令执行：`host` 与 `docker` 两个执行器、流式回显、进程树终止、`GAI_EXECUTOR=off` 降级 | 已完成 |
| P5 | MCP：第三方 MCP 管理（`gaca mcp`）+ 知识库服务（`servers/rag.py`、`mcps/rag.py`、`gaca kb`） | 已完成 |
| P6 | 提示词模板外部化（`prompts/`）与技能三层加载（`skills/`、`~/.gaca/skills/`、`.gaca/skills/`） | 已完成 |
| P7 | 容器化：`Dockerfile`、`.dockerignore`、`docker-compose.yml`（含 DooD 可选档） | 已完成 |
| P8 | 编码体验补齐：headless 模式（`-p`、JSON 输出、退出码表）、可配置权限系统、项目根 `AGENTS.md` 注入、自定义 subagents、todo、diff / 撤销、token 统计 | 待开始 |

## 后续重点

P8 的每一项都只依赖 `cli/` + `agents/` + `config/`，不再引入新的顶层模块。
按以下顺序推进，前一项是后一项的基础：

1. **headless 模式**——CI、脚本与批处理都需要它；同时把退出码语义定死。
2. **可配置权限系统**——工具级 allow / deny / ask、路径规则、会话内「总是允许」。
   现有 HITL 只覆盖危险命令，粒度不够。
3. **项目根 `AGENTS.md` 注入**——让仓库自带的行为约定随项目生效。
4. **自定义 subagents**（已完成）——两层 `.gaca/agents/` 定义、`/agents` 查看。当前只有 deepagents 自动注入的 `general-purpose` 之外的这项补齐。
5. **todo / diff / token 统计**——体验项，互不依赖。
