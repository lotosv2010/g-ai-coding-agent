# 项目要求

本文是项目要求的唯一落点：记录智能体要具备的能力、总体架构与关键技术选型。实现进度见 `docs/roadmap.md`，架构细节见 `docs/architecture.md`。

## 项目目标

智能体要覆盖三条主线：

1. **AI 辅助编程**：在本地完成前后端开发。
2. **AI 持续集成**：把项目部署到虚拟机上。
3. **AI 代码运行**：代码放到沙盒里运行，并回收运行结果。

## 总体架构

![总体架构](https://cdn.nlark.com/yuque/0/2025/png/375559/1750560212012-5854f946-c519-46f9-a32a-2fe1df1d8eb0.png)

上图由三块组成，文字复述如下，避免图片失效后丢失信息：

- **Agent**：大模型（Models）+ Prompts + Memory + Tools。模型负责决策，Prompts 定义角色与约束，Memory 保存多轮上下文，Tools 是可被调用的能力集合。
- **MCP**：Agent 与外部系统之间的工具协议层。既包含内置的 File / Shell / Perl Tools，也包含自研的 RAG / VM / FaaS / MySQL Tools。
- **Sandbox**：真正执行代码的环境，由 Lima-VM 承载，内部运行 Docker（Nginx）、OpenFaaS、MySQL 以及 CLI 工具链。

## Agent

### 模型

| 模型 | 用途 |
| --- | --- |
| Qwen3 | 通用推理与工具调用 |
| Qwen MAX | 复杂任务、长上下文 |
| DeepSeek R1 | 深度推理 |

仓库通过统一的 provider 注册表接入模型，当前保留 `anthropic` / `openai` / `deepseek` 三个 provider。

### 组成

- **Prompts**：角色、工具使用规范、输出格式约束。
- **Memory**：分三层——单次会话的消息历史经 LangGraph checkpointer 落 SQLite（`GAI_SESSION_DB`，
  默认 `~/.gaca/projects/<项目 key>/sessions.db`，见 `docs/specs/006-session-memory.md`）；
  跨会话的工作笔记按天落项目状态目录 `memory/notes/`；
  记忆分全局与项目两层：全局 `~/.gaca/memory/` 放 `SOUL.md` / `USER.md`（跨项目复用），
  项目状态目录 `memory/` 放 `AGENTS.md` / `TOOLS.md` / `MEMORY.md` / `notes/`，每次启动注入系统提示
  （见 `docs/specs/008-memory.md`、`docs/specs/009-directory-layout.md`）。
- **Tools**：单一职责的工具函数，用 `@tool` 装饰，入参用 Pydantic 模型。

### 能力要求

- 多轮对话：以 LangGraph 图编排，会话消息与图状态经 checkpointer 持久化，`thread_id` 为会话键；
  工作区文件是宿主机真实文件（虚拟根 `/`），不再进入图状态；可跨进程续接、可切换会话。
  不用已弃用的 `RunnableWithMessageHistory`，理由见 `docs/specs/006-session-memory.md`。
- 多 Agent 协同 / 工作流：基于 LangGraph 编排，子 Agent 的职责与工具集分离。当前只有 deepagents
  自动注入的 `general-purpose` 子 agent 与 `task` 工具，自定义 subagents 尚未接入。

## MCP

### 内置 Tools

| 工具 | 说明 | 现状 |
| --- | --- | --- |
| File | 读写、检索文件 | 已由 deepagents `FilesystemMiddleware` 提供（虚拟根 `/` = 工作区，另路由 `/memory/`、`/global-memory/`） |
| Shell | 执行命令 | 已由 deepagents `execute` 工具提供，后端为 `runtime/` 的四种执行器（默认宿主机）；危险命令经 HITL 审批，见 `docs/specs/010-command-execution.md` |
| Perl | 文本处理（正则、批量替换） | 未实现 |

### 自研 Tools

| 工具 | 对接系统 | 落点 |
| --- | --- | --- |
| RAG Tools | 阿里云百炼知识库（托管） | `servers/rag.py` + `mcps/rag.py`（只读 MCP 服务；客户端在 `rag/`，见 `docs/specs/015-rag-mcp-service.md`） |
| VM Tools | 沙盒虚拟机的生命周期控制 | `servers/vm.py` + `mcps/vm.py` |
| FaaS Tools | 后端服务（OpenFaaS）控制 | `servers/faas.py` + `mcps/faas.py` |
| MySQL Tools | 数据库控制 | `servers/mysql.py` + `mcps/mysql.py` |

需要本地状态或独立鉴权的自研服务遵循「一个服务一个模块」的成对结构，Agent 侧只经 `mcps/` 访问，
不 import 服务端实现。知识库检索同样走这套结构：服务端只读（`kb_search` / `kb_list`），
业务实现在 `rag/`，由服务端与 CLI 共用（015）。

知识库的**写侧**（上传文档、建索引、追加、删除）不进 Agent 工具面，只经 CLI 命令组 `gaca kb` 暴露，
客户端在 `rag/bailian.py`（百炼 OpenAPI SDK，见 `docs/specs/014-bailian-knowledge-base-admin.md`）。

## Sandbox

| 组件 | 用途 |
| --- | --- |
| Lima-VM | 沙盒虚拟机，提供隔离的 Linux 执行环境 |
| Docker + Nginx | 承载并反向代理前后端服务 |
| OpenFaaS | 部署函数化后端服务 |
| MySQL | 业务数据库 |
| CLI 工具链 | `docker` / `docker-compose` / `node` / `npm` / `faas-cli` |

命令执行统一封装在 `runtime/`：`executor.py` 定义 `Executor` 协议与 `resolve_executor()`，
`host` / `wsl` / `docker` / `lima` 各一个实现；Agent 代码只经 `SandboxExecBackend` 使用它，
不得直接 `subprocess` 调 `limactl`（见 `docs/specs/010-command-execution.md`）。

## 技术选型

| 组件 | 用途 | 仓库落点 |
| --- | --- | --- |
| LangChain | 模型与 Runnables 编排 | `llm/` |
| LangGraph | 多 Agent 协同 / 工作流 | `agents/` |
| deepagents | 智能体装配（`create_deep_agent`） | `agents/` |
| fastmcp | MCP 服务端 / 客户端 | `servers/` `mcps/` |
| Typer + Rich | 命令行入口与终端渲染 | `cli/` |
| Pydantic Settings | 配置加载 | `config/` |

## 协作方式

项目只使用 **Claude Code CLI** 作为编码工具，仓库内不保留 Cursor 等其他编码器的规则资产。

- 仓库规则：`CLAUDE.md`（唯一规则源）
- 已知坑：`docs/pitfalls.md`
- 规格文档：`docs/specs/<编号>-<主题>.md`，先写规格再写码
