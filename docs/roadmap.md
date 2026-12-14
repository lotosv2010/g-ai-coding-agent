# 路线图

| 阶段 | 主题 | 交付物 | 状态 |
| --- | --- | --- | --- |
| P0 | 骨架 | 目录树、工程底座、vibe coding 资产 | 已完成 |
| P1 | 模型接入 | `config` + `llm` 三个内置 provider（`anthropic` / `openai` / `deepseek`）与自定义模型源注册表、别名表与按角色取模型 | 已完成（`docs/specs/004-model-access.md`） |
| P2 | 智能体核心 | `create_deep_agent` 装配、文件工具、权限（`FilesystemPermission(mode="deny")` + `execute` 的 HITL 审批） | 进行中（`agents/assembly.py` 已落地，`CompositeBackend` 以工作区为虚拟根并路由记忆；`docs/specs/001-agent-core.md`） |
| P3 | CLI | 首次配置向导、REPL（`/` 命令菜单、spinner、懒加载导入）、`--model`、`/model` 方向键切换、`--trace`；会话记忆（checkpointer + `/new` `/resume`）已落地 | 已完成（无自动化测试；`docs/specs/005-cli-and-config.md`、`docs/specs/006-session-memory.md`） |
| P3.5 | 长期记忆 | 两层记忆（全局 `~/.gaca/memory/` + 项目状态目录 `memory/`）、按天笔记、`remember` 工具、`/memory`；`GAI_MEMORY_ENABLED` 可关 | 已完成（`docs/specs/008-memory.md`、`docs/specs/009-directory-layout.md`） |
| P4 | 命令执行 | `runtime/` 四种执行器（`host` / `wsl` / `docker` / `lima`）、危险命令审批、`/sandbox`；Lima 实例生命周期与工作区同步仍待补 | 进行中（`docs/specs/010-command-execution.md`） |
| P5 | VM MCP | `servers/vm.py` + `mcps/vm.py` | 待开始 |
| P6 | 部署链路 | MySQL / FaaS MCP、`deploy/` 资产 | 待开始 |
| P7 | RAG 与打磨 | 知识库检索经本地 MCP 服务（`servers/rag.py`，工具 `kb_search` / `kb_list`，`/rag` 可试检索，`docs/specs/015-rag-mcp-service.md`）；可观测性、文档待开始 | 进行中 |

项目要求见 `docs/requirements.md`。
