# 路线图

| 阶段 | 主题 | 交付物 | 状态 |
| --- | --- | --- | --- |
| P0 | 骨架 | 目录树、工程底座、vibe coding 资产 | 已完成 |
| P1 | 模型接入 | `config` + `llm` 四 provider 注册表、别名表与按角色取模型 | 已完成（`docs/specs/004-model-access.md`） |
| P2 | 智能体核心 | `create_deep_agent` 装配、文件工具、权限 | 进行中（`agents/assembly.py` 已落地，`FilesystemBackend` 限定 `workspace/`；`docs/specs/001-agent-core.md`） |
| P3 | CLI | 首次配置向导、REPL、`--model`、`/model` 切换；会话记忆（checkpointer + `/new` `/sessions`）已落地，`--trace` 待补 | 进行中（`docs/specs/005-cli-and-config.md`、`docs/specs/006-session-memory.md`） |
| P4 | 沙盒运行时 | Lima VM 实例、`runtime/lima.py`、`BaseSandbox` 实现 | 待开始 |
| P5 | VM MCP | `servers/vm.py` + `mcps/vm.py` | 待开始 |
| P6 | 部署链路 | MySQL / FaaS MCP、`deploy/` 资产 | 待开始 |
| P7 | RAG 与打磨 | 知识库工具、可观测性、文档 | 待开始 |

项目要求见 `docs/requirements.md`。
