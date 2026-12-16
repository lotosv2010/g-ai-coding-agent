# 项目要求

本文是项目要求的唯一落点：记录智能体要具备的能力、总体架构与关键技术选型。
实现进度见 `docs/roadmap.md`，架构边界见 `docs/architecture.md`。

## 项目目标

一个**单主线的 CLI 编码智能体**：在终端里与模型多轮对话，直接读写用户项目、执行命令、
检索知识库。不承担持续集成、虚拟机编排或服务端部署。

```
cli 入口  →  agent（model / memory / mcp / skills / tools / rag / prompt 模板）  →  执行（宿主机 / docker）
```

## Agent

### 模型

仓库通过统一的 provider 注册表接入模型，当前保留 `anthropic` / `openai` / `deepseek` 三个内置
provider，另支持自定义模型源。别名表与按角色取模型在 `llm/`，配置在 `config/`。

### 组成

- **Prompts**：角色、工具使用规范、输出格式约束。已成文的模板放在 `prompts/*.md`，
  用户可用 `~/.gaca/prompts/<name>.md` 覆盖；替换一律显式占位（`{{execution}}`），不做 `str.format`。
- **Memory**：分三层——
  1. 单次会话的消息历史经 LangGraph checkpointer 落 SQLite（`GAI_SESSION_DB`，
     默认 `~/.gaca/projects/<项目 key>/sessions.db`）；
  2. 跨会话的工作笔记按天落项目状态目录 `memory/notes/`；
  3. 长期记忆分全局与项目两层：全局 `~/.gaca/memory/` 放 `SOUL.md` / `USER.md`（跨项目复用），
     项目状态目录 `memory/` 放 `AGENTS.md` / `TOOLS.md` / `MEMORY.md` / `notes/`，每次启动注入系统提示。
- **Skills**：按需加载的方法与红线。三个来源按「内置 → 用户 → 项目」排序，同名技能后者覆盖前者：

  | 来源 | 目录 | 说明 |
  | --- | --- | --- |
  | 内置 | 包内 `skills/<name>/SKILL.md` | 随版本发布，只读 |
  | 用户 | `~/.gaca/skills/<name>/SKILL.md` | 自己写，跨项目复用 |
  | 项目 | `<项目根>/.gaca/skills/<name>/SKILL.md` | 跟随仓库分发 |

  走 deepagents 的 `SkillsMiddleware`：系统提示里只出现名称与描述，模型命中任务后
  `read_file` 读 `SKILL.md` 全文，避免把全部技能正文塞进上下文。
- **Tools**：单一职责的工具函数，用 `@tool` 装饰，入参用 Pydantic 模型。

### 能力要求

- 多轮对话：以 LangGraph 图编排，会话消息与图状态经 checkpointer 持久化，`thread_id` 为会话键；
  工作区文件是宿主机真实文件（虚拟根 `/`），不进入图状态；可跨进程续接、可切换会话。
- 子 Agent：在 deepagents 自动注入的 `general-purpose` 之外，支持两层自定义子 Agent
  （`task` 工具按名称派发）：

  | 来源 | 目录 |
  | --- | --- |
  | 用户 | `~/.gaca/agents/<name>.md` |
  | 项目 | `<项目根>/.gaca/agents/<name>.md` |

  同名项目覆盖用户。frontmatter 只有 `name` / `description` 与可选 `tools`，Markdown 正文即
  `system_prompt`。`tools` 写本产品工具名（`read_file`、`grep`、`execute`、`remember` 等）收窄
  子 Agent 的工具表，不写则继承父 Agent 全部工具。子 Agent 继承父模型的权限与 `execute` 审批，
  但不继承技能。定义在装配时静态编译，改完需重启或 `/model` 重建；`/agents` 查看加载结果与告警。

## MCP

### 内置 Tools

| 工具 | 说明 | 现状 |
| --- | --- | --- |
| File | 读写、检索文件 | 由 deepagents `FilesystemMiddleware` 提供（虚拟根 `/` = 工作区，另路由 `/memory/`、`/global-memory/`、`/logs/`、`/artifacts/`、`/skills/*`） |
| Shell | 执行命令 | 由 deepagents `execute` 工具提供，后端为 `runtime/` 的 `host` 或 `docker` 执行器（`GAI_EXECUTOR=off` 时工具不出现）；危险命令经 HITL 审批 |

### 自研 Tools

| 工具 | 对接系统 | 落点 |
| --- | --- | --- |
| RAG Tools | 阿里云百炼知识库（托管） | `servers/rag.py` + `mcps/rag.py`（只读 MCP 服务 `kb_search` / `kb_list`；客户端在 `rag/`） |

需要本地状态或独立鉴权的自研服务遵循「一个服务一个模块」的成对结构，Agent 侧只经 `mcps/`
访问，不 import 服务端实现。知识库的写侧（上传文档、建索引、删除）不进 Agent 工具面，
只经 CLI 命令组 `gaca kb` 暴露，客户端在 `rag/bailian.py`。

第三方 MCP 服务用 `gaca mcp add / list / get / remove` 管理，会话内用 `/mcp` 查看连接状态。

## 命令执行

| 执行器 | 行为 | 何时用 |
| --- | --- | --- |
| `host`（`auto` 的默认结果） | 直接在工作区跑命令，流式回显，Ctrl+C 终止整棵进程树 | 本机已有工具链 |
| `docker` | 每次 `docker run --rm`，bind mount 宿主工作区 | 不想污染本机、需要固定镜像 |
| `off` | 不装配 `execute` 工具，只能读写文件 | 缺 node/docker 或只想改文件 |

统一封装在 `runtime/`：`executor.py` 定义 `Executor` 协议与 `resolve_executor()`，
`host.py` / `docker.py` 各一个实现；Agent 代码只经 `agents/exec_backend.py` 的
`CommandExecBackend` 使用它，不得直接 `subprocess` 调底层工具。

`gaca` 自身也可以跑在容器里（`Dockerfile` + `docker-compose.yml`）。这与 `docker` 执行器
是两件事：容器里的 gaca 默认仍用 `host` 执行器（即在 gaca 容器内执行），
要用 `docker` 执行器需显式启用 compose 的 `docker-exec` profile（挂宿主 `docker.sock`）。

## 技术选型

| 组件 | 用途 | 仓库落点 |
| --- | --- | --- |
| LangChain | 模型与 Runnables 编排 | `llm/` |
| LangGraph | 图编排与会话持久化 | `agents/` |
| deepagents | 智能体装配（`create_deep_agent`）、文件工具、技能 | `agents/` |
| fastmcp | MCP 服务端 / 客户端 | `servers/` `mcps/` |
| Typer + Rich | 命令行入口与终端渲染 | `cli/` |
| Pydantic Settings | 配置加载 | `config/` |
| uv + hatchling | 依赖管理与打包 | `pyproject.toml` |

## 协作方式

项目只使用 **Claude Code CLI** 作为编码工具，仓库内不保留其他编码器的规则资产。

- 仓库规则：`CLAUDE.md`（唯一规则源）
- 已知坑：`docs/pitfalls.md`
- 设计决策：写进模块 docstring 与 `docs/architecture.md`，不另设规格文档
