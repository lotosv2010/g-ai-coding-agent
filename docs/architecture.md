# 架构

单主线：**CLI 编码智能体**。所有代码都服务于「终端里跟模型对话，直接改用户项目」。

## 分层

```
┌──────────────────────────────────────────────────────────────┐
│ cli/      REPL、斜杠命令、渲染、向导、gaca mcp / gaca kb       │
└──────────────────────────┬───────────────────────────────────┘
                           │
┌──────────────────────────▼───────────────────────────────────┐
│ agents/   装配（assembly）+ memory + sessions + approval      │
│           exec_backend（execute 工具）                        │
└──┬──────┬──────┬──────┬──────┬─────────────┬─────────────────┘
   │      │      │      │      │             │
┌──▼──┐┌──▼──┐┌──▼──┐┌──▼──┐┌──▼────────┐┌───▼──────┐
│llm/ ││tools││mcps/││skill││ prompts/   ││ runtime/ │
└─────┘└─────┘└──┬──┘└─────┘└────────────┘└──────────┘
                 │ stdio                        host / docker
            ┌────▼─────────┐
            │ servers/rag  │  唯一自研 MCP 服务（独立进程）
            └────┬─────────┘
            ┌────▼────┐
            │  rag/   │  百炼知识库共享库
            └─────────┘
```

依赖严格单向：`config ← llm / runtime ← tools / mcps ← agents ← cli`。
`servers/` 是独立进程，Agent 侧只能经 `mcps/` 访问，不得 import 服务端实现；
`rag/` 只依赖 `config`，被 `servers/rag.py` 与 `cli/` 复用。

## 目录职责

| 目录 | 职责 |
| --- | --- |
| `config/` | 设置加载、路径解析、配置读写。`layout.py` 的 `RuntimePaths` 是「路径从哪来」的唯一答案 |
| `llm/` | provider 注册表、模型别名、按角色取模型 |
| `runtime/` | `executor.py`（`Executor` 协议、`resolve_executor()`、`run_capture`）、`host.py`、`docker.py`、`policy.py`（危险命令判定） |
| `tools/` | Agent 侧工具函数 |
| `mcps/` | MCP 客户端；`servers/` 的实现只能从这里进来 |
| `servers/` | 自研 MCP 服务进程；当前只有 `rag.py` |
| `rag/` | 百炼知识库客户端与检索逻辑 |
| `agents/` | 智能体装配与运行时行为：`assembly.py`、`memory.py`、`sessions.py`、`approval.py`、`exec_backend.py`、`skills.py`、`subagents.py` |
| `prompts/` | 系统提示模板（`.md`，随包分发，可被 `~/.gaca/prompts/` 覆盖） |
| `skills/` | 内置技能（`<name>/SKILL.md`，随包分发，只读） |
| `cli/` | Typer 入口、REPL、`/` 命令解析与渲染 |

## 文件系统路由

deepagents 的 `CompositeBackend` 按最长前缀把虚拟路径分派到不同物理目录。
模型看到的是统一的 `/`，实际落点如下：

| 虚拟路径 | 落到 | 用途 |
| --- | --- | --- |
| `/` | 工作区（启动目录，或 `GAI_WORKSPACE_DIR`） | 用户的真实项目文件 |
| `/memory/` | `<state_dir>/memory/` | 项目记忆（`AGENTS.md` / `TOOLS.md` / `MEMORY.md` / `notes/`） |
| `/global-memory/` | `~/.gaca/memory/` | 全局记忆（`SOUL.md` / `USER.md`） |
| `/logs/` | `<state_dir>/logs/` | 命令完整输出 |
| `/artifacts/` | `<state_dir>/artifacts/` | 压缩历史、大工具结果、blob 归档 |
| `/skills/builtin/` | 包内 `skills/` | 内置技能（只读） |
| `/skills/user/` | `~/.gaca/skills/` | 用户技能 |
| `/skills/project/` | `<project_root>/.gaca/skills/` | 项目技能 |

`artifacts_root` 必须显式设成 `"/artifacts"`。默认值 `"/"` 会让 deepagents 的
`conversation_history/`、`large_tool_results/`、`blobs/` 全部写进**工作区根**，
违反「工作区只放用户产物」。这是一条容易回归的约束，改动 `CompositeBackend` 时要盯住。

路由前缀之外没有物理落点：`FilesystemMiddleware` 设权限规则时，规则路径必须落在某个路由前缀内，
否则 `_set_permissions()` 直接抛 `NotImplementedError`——这让「新增路由」比「给工作区加权限规则」更安全。

## 执行

`runtime/` 里有且只有两个执行器，外加一个关闭档：

| 值 | 结果 |
| --- | --- |
| `auto` | 解析成 `host` |
| `host` | 直接在工作区跑，流式回显，取消时终止整棵进程树 |
| `docker` | 每次 `docker run --rm`，bind mount 宿主工作区 |
| `off` | 不装配 `execute` 工具（模型看不到该工具，而非调用报错） |

`agents/exec_backend.py` 的 `CommandExecBackend` 把 `Executor` 适配成 deepagents 的后端协议，
是 Agent 侧唯一入口。Agent 代码不得直接 `subprocess` 调底层工具。

`gaca` 自身跑在容器里（`Dockerfile` + `docker-compose.yml`）与 `docker` 执行器是两件不同的事：

- **gaca 容器化**：这个 CLI 进程在容器里，默认 `GAI_EXECUTOR=host`，命令在 gaca 容器内执行；
- **docker 执行器**：命令再进一个一次性容器。两者叠加（DooD）需要挂宿主 `docker.sock`、
  镜像内置 docker CLI、工作区按同一绝对路径挂载，所以走 compose 的 `docker-exec` profile 显式开启。

## 技能

技能 = 一段按需加载的方法与红线，不是常驻提示词。

- 三个来源 `/skills/builtin/`、`/skills/user/`、`/skills/project/` 依次传给
  `create_deep_agent(skills=[...])`，**后者同名覆盖前者**；
- 系统提示里只出现名称与描述（`SkillsMiddleware` 在 `before_agent` 写入 `skills_metadata`），
  模型命中后 `read_file` 读 `SKILL.md` 全文；
- 列表按 thread 缓存，会话内改技能不生效，`/skills reload` 清掉缓存后下一轮重扫；
- 源目录不存在会进系统提示的 `<skill_load_warnings>`，所以 `resolve_runtime_paths()` 会预建
  用户 / 项目技能目录（它们是 `~/.gaca` 与 `.gaca/` 下的目录，不是工作区）。

## 子 Agent

`agents/subagents.py` 把三层 `.md` 定义编译成 deepagents 的声明式 `SubAgent`：

- 来源按「包内 `subagents/` → `~/.gaca/agents/` → `<项目根>/.gaca/agents/`」扫描，同名后者
  覆盖前者；`general-purpose` 是 deepagents 自动注入的名字，禁止占用（同名定义会抑制默认 GP）；
- 内置两份走通用约定：`explore`（只读定位代码）与 `reviewer`（只读审查改动），都只声明
  文件工具；项目专属规则放项目层，用同名定义覆盖即可，不要往内置定义里写死某个仓库的分层；
- `create_deep_agent(subagents=...)` 在**构图时静态编译**，改定义要 `/model` 重建或重启，
  没有热重载；`/agents` 展示的是装配结果，不是磁盘现状；
- `tools` 有两条通道：文件工具名（`read_file` / `grep` / `execute` …）替换该子 Agent 的
  `FilesystemMiddleware`，其余按名映射到当前工具表（`remember`、MCP 工具）。**省略 `tools` 键**
  才继承父的全部工具，`tools: []` 只清空非内置工具；
- 子 Agent 继承父的 `permissions` 与 `interrupt_on`（`execute` 仍弹审批），不继承技能与
  自定义中间件（`GacaMemoryMiddleware` 不参与子 Agent）。

## 提示词

`prompts/*.md` 是模板，`prompts/__init__.py::load()` 负责读：先看 `~/.gaca/prompts/<name>.md`，
没有再用包内资源。占位替换一律用 `str.replace("{{name}}", ...)`，
**不用 `str.format()`**——模板可被用户编辑，`{` 会触发 `KeyError`。

`system.md` 的组成顺序：身份与语气 → 执行说明（`{{execution}}`）→ 技能 → 记忆 →
MCP 段 → RAG 段。后两段是条件拼接，不占模板占位。

## 边界

- `runtime/` 只有 `host` 与 `docker`。没有 VM、没有 WSL、没有 FaaS、没有部署链路。
- `servers/` 只有 `rag.py`。新增自研服务遵循「一个服务一个模块」的成对结构
  （`servers/<name>.py` + `mcps/<name>.py`）。
- Agent 只能写 `RuntimePaths.workspace_root` 以内或上述路由前缀之下的路径。
- `.env` 内容不进代码、文档与镜像：API Key 只走运行时环境变量。
