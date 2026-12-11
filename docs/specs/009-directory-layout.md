# 009 目录布局与运行时路径

## 目标

把**系统状态**（配置、会话库、长期记忆）从用户可见的工作区中彻底分离出去，落到
`~/.gaca/`（跨项目）与 `~/.gaca/projects/<key>/`（按项目隔离）。工作区缺省就是启动目录，
只承载用户产物，并支持通过 `--workspace` 指向任意已有目录。

同时把「项目根 / 工作区 / 状态目录 / 会话库」的推导收敛到**一处**（`RuntimePaths`），
消除 `cli/`、`agents/sessions.py`、`agents/memory.py` 各自对 `Path.cwd()` 的隐式解析。

## 目录结构

```
~/.gaca/                                 # 全局系统目录
├── config.json                          # 用户级配置（0600）
├── memory/                              # 全局记忆（跨项目复用）
│   ├── SOUL.md                          # 身份与语气（智能体只读）
│   └── USER.md                          # 用户画像（可写）
└── projects/
    └── D--github-g-ai-coding-agent/     # 由项目根绝对路径派生
        ├── sessions.db                  # checkpointer + gaca_sessions
        ├── memory/                      # 项目记忆
        │   ├── AGENTS.md
        │   ├── TOOLS.md
        │   ├── MEMORY.md
        │   └── notes/YYYY-MM-DD.md
        ├── logs/                        # 命令完整输出（超限时平台自动落盘，虚拟路径 /logs/）
        └── mcp/<服务名>/                # stdio MCP 子进程的缺省 cwd（浏览器 profile 等）

<项目根>/                                  # 启动目录：同时是缺省工作区，智能体产物落在这里
└── .gaca/config.json                    # 项目级配置覆盖（可选、不入库）
```

## 解析规则

| 概念 | 默认（无 `-w`） | `gaca -w DIR` |
| --- | --- | --- |
| `project_root` | `Path.cwd()` | `DIR.expanduser().resolve()` |
| `workspace_root` | `project_root`（启动目录） | `project_root` 本身 |
| `state_dir` | `~/.gaca/projects/<key(project_root)>` | 同左 |
| `session_db` | `<state_dir>/sessions.db` | 同左 |
| `project_memory` | `<state_dir>/memory/` | 同左 |
| `global_memory` | `~/.gaca/memory/` | 同左 |
| 项目级配置 | `<project_root>/.gaca/config.json` | 同左 |

覆盖优先级：CLI 实参（`-w`）> `Settings.workspace_dir`（`GAI_WORKSPACE_DIR`）> 默认推导；
`Settings.state_dir`（`GAI_STATE_DIR`）> 默认 `<projects_root>/<key>`；
`Settings.session_db`（`GAI_SESSION_DB`）> 默认 `<state_dir>/sessions.db`。
`GAI_SESSION_DB=:memory:` 仍表示内存库。

### `project_key`

对 `resolve()` 后的路径做清洗：

1. `:` `\` `/` 空格及其他非 `[A-Za-z0-9._-]` 字符替换为 `-`；
2. 去掉首尾 `-`；**不折叠**连续 `-`（`D:\` 替换后仍是 `D--`，保留路径结构的可读性）；
3. 超过 64 字符时截断并追加 `-<sha1(路径)[:8]>`；
4. 清洗后为空时用 `root-<sha1[:8]>`。

例：`D:\github\g-ai-coding-agent` → `D--github-g-ai-coding-agent`。
不同项目清洗后可能撞名（如 `a/b` 与 `a\b`），撞名时二者共享状态目录，属已知取舍。

### 为什么状态放在 `~/.gaca`

- `~/.gaca` 只放**用户看不见的系统状态**（配置、会话库、记忆、MCP profile）：用户说
  「建个项目」时产物落在启动目录，而不是某个隐藏路径里。
- 清理工作区（启动目录或被 `-w` 指向的目录）不会删掉会话历史与记忆。
- 会话库不在智能体可写区，`FilesystemPermission` 的 protect 逻辑从「常规」降级为「兜底」。
- 工作区可以指到已有项目（`gaca -w DIR`），智能体写文件即写进该项目，无需再复制。

## 两层记忆

| 层 | 目录 | 虚拟路径 | 文件 |
| --- | --- | --- | --- |
| 全局 | `~/.gaca/memory/` | `/global-memory/` | `SOUL.md`、`USER.md` |
| 项目 | `<state_dir>/memory/` | `/memory/` | `AGENTS.md`、`TOOLS.md`、`MEMORY.md`、`notes/` |

注入顺序：全局 `SOUL` → 全局 `USER` → 项目 `AGENTS` → 项目 `TOOLS` → 项目 `MEMORY`
→ 昨日笔记 → 今日笔记（稳定内容在前、每日变化在后，配合尾部缓存断点）。

预算：`SOUL` 1500（保开头）、`USER` 3000（保结尾）、`AGENTS` 3000（保开头）、
`TOOLS` 1500（保开头）、`MEMORY` 4000（保结尾）、昨日 1500（保结尾）、今日 3000（保结尾）。

写入边界：

- 项目记忆是常规写区，`remember` 固定写 `/memory/notes/`。
- 全局 `SOUL.md` 由用户维护，智能体只读：`FilesystemPermission(operations=["write"],
  paths=["/global-memory/SOUL.md"], mode="deny")`，精确文件名，不用通配符。
- 全局 `USER.md` 可写，用于跨项目沉淀用户画像。

## 装配：`CompositeBackend`

记忆经虚拟前缀路由到后端，`MemoryMiddleware` 仍通过对 backend `download_files` 读取：

```python
CompositeBackend(
    default=FilesystemBackend(root_dir=str(paths.workspace_root), virtual_mode=True),
    routes={
        "/memory/": FilesystemBackend(root_dir=str(paths.project_memory), virtual_mode=True),
        "/global-memory/": FilesystemBackend(root_dir=str(paths.global_memory), virtual_mode=True),
        "/logs/": FilesystemBackend(root_dir=str(paths.logs_dir), virtual_mode=True),
    },
)
```

虚拟根 `/` 即工作区；`/memory/`、`/global-memory/`、`/logs/` 是映射到宿主状态目录的虚拟目录，
shell 里不可达，只能通过文件工具读写。`/logs/` 由 `execute` 在输出超限时写入完整结果并回传文件名，
工作区里不留临时日志。

## `RuntimePaths`

`config/layout.py`：

```python
@dataclass(frozen=True, slots=True)
class RuntimePaths:
    project_root: Path
    workspace_root: Path
    state_dir: Path
    session_db: Path | None        # None = :memory:
    project_memory: Path
    global_memory: Path
    logs_dir: Path                 # <state_dir>/logs/，映射为虚拟路径 /logs/

def resolve_runtime_paths(*, settings: Settings, workspace_arg: Path | None) -> RuntimePaths
```

由 `cli/main.py` 调用一次，结果放进 `ctx.obj`，向下传给 REPL 与 `build_agent`。
`resolve_runtime_paths` 负责 `resolve()` 与状态/记忆目录的 `mkdir(parents=True, exist_ok=True)`；
`workspace_root` **只解析不创建**——用户没提出建项目时不应凭空多出一个空目录，工作区在智能体
首次 `write_file` 时由 `FilesystemBackend` 连同父目录一并创建（此时 `ls /` 报
`path_not_found` 属正常，提示词已说明）。`gaca -w DIR` 同理，写文件时才落 `DIR`。

`Settings` 新增 `state_dir: Path | None`；`workspace_dir` / `session_db` 改为 `Path | None`，
`None` 表示按上表推导。`set_project_root()/get_project_root()` 提供项目根，供
`FileConfigSource` 读取项目级 `.gaca/config.json`；CLI 改动项目根后需 `get_settings.cache_clear()`。

## `--workspace`

- 缺省（不带 `-w`）：`project_root = Path.cwd()`，工作区就是启动目录本身——用户在当前目录
  说「建个项目」，项目就建在当前目录下。
- `gaca -w DIR`：`project_root = DIR`，工作区就是 `DIR` 本身。
- 项目级配置随之读取 `DIR/.gaca/config.json`。
- 状态目录随 `project_root` 派生，同名不同路径的项目互不干扰。

## 旧数据

旧版落在 `<workspace_root>/` 里的 `sessions.db` 与 `memory/` 不再自动迁移，也没有迁移命令；
需要保留时手工移到 `~/.gaca/projects/<key>/`（会话库、项目记忆）与 `~/.gaca/memory/`（`SOUL.md`、`USER.md`）。

## 边界

- P4 接入执行沙盒时，`CompositeBackend` 若承载可执行后端，权限路径必须落在路由前缀内
  （deepagents `_all_paths_scoped_to_routes`），否则 `NotImplementedError`。届时需把
  `sessions.db` 的保护改成路由或去掉。
- 上游 `CompositeBackend.ls("/")` 会把 `/memory`、`/global-memory` 当作根下的虚拟目录列出；
  `assembly._WorkspaceBackend` 在根路径隐藏它们，避免智能体把挂载点当成工作区目录。
- 全局记忆只读仅靠精确文件名的 deny 规则；`remember` 直写宿主文件、绕过权限，但只写项目记忆。
- 状态目录不参与 `store=` / 向量检索；不做跨项目记忆同步。

## 验收

1. 仓库根 `gaca`：banner 显示工作区为启动目录（仓库根），状态目录
   `~/.gaca/projects/<key>/`；智能体新建的项目落在启动目录下；`sessions.db`、项目 `memory/`
   落在状态目录，`~/.gaca/memory/{SOUL,USER}.md` 生成。状态目录里不再出现 `workspace/`。
2. `/memory` 分「全局 / 项目」两组；`/new`、重启后 `/resume` 仍能续接。
3. 说「记住：…」写入项目 `notes/YYYY-MM-DD.md`；`edit_file /global-memory/USER.md` 成功，
   `/global-memory/SOUL.md` 被拒。
4. `gaca -w <dir>`：banner 与写入路径均为 `<dir>`；状态目录按 `<dir>` 派生。
5. `GAI_SESSION_DB=:memory:` 走内存库；`GAI_STATE_DIR` 覆盖状态根。
