# 007 工作区文件系统

## 目标

把 deepagents 内置的文件工具落到宿主机上用户可见的**工作区**，让智能体直接读写其中真实的文件与子目录；
同时把系统状态（会话库、记忆）放到工作区**之外**，清理工作区不再丢历史。

目录划分、`--workspace` 与两层记忆的完整推导见 `docs/specs/009-directory-layout.md`。

## 决策

| 决策点 | 选择 | 原因 |
| --- | --- | --- |
| 后端 | `CompositeBackend(default=FilesystemBackend(<工作区>, virtual_mode=True), routes={...})` | 虚拟根 `/` 是工作区；`/memory/`、`/global-memory/`、`/logs/` 按前缀路由到宿主状态目录 |
| 工作区根 | `RuntimePaths.workspace_root` | 默认是启动目录；`GAI_WORKSPACE_DIR` 可换成别处；`gaca -w DIR` 时就是 `DIR` 本身 |
| 临时输出 | `<state_dir>/logs/`（虚拟 `/logs/`） | 命令输出超限时平台落盘完整内容；工作区只放用户产物，不留 `.gaca-*.log` |
| 装配位置 | `build_agent()` 在 `backend=None` 时装配 | CLI 无需改动；显式传 `backend` 仍可覆盖（此时不装记忆） |
| 系统状态位置 | `~/.gaca/projects/<key>/`（会话库 + 项目记忆） | 不在智能体可写区，清理工作区不影响历史与记忆 |
| 会话库保护 | `_protect_session_db()` 兜底 | 默认会话库不在工作区内，返回空表；仅当 `GAI_SESSION_DB` 显式指回工作区才生成 deny。启用命令执行时该情况直接启动失败（权限路径无法与执行后端共存），见 `010-command-execution.md` |
| 全局 `SOUL.md` | `FilesystemPermission(operations=["write"], paths=["/global-memory/SOUL.md"], mode="deny")` | 身份与语气只由用户维护；精确文件名，不用通配符 |

`delete` 可删文件，也可递归删除目录（deepagents 默认能力）。

会话库兜底规则必须列**精确文件名**（`sessions.db` 及 `-wal` / `-shm` / `-journal` 旁路文件）：
deepagents 对首段含通配符的 deny 规则（如 `/sessions.db*`）按「可匹配任意位置」处理，
会连带拦掉工作区内所有目录删除。

工具清单沿用 deepagents 默认：`ls / read_file / write_file / edit_file / delete / glob / grep`；
默认启用命令执行时另加 `execute`，其 default 后端换成 `SandboxExecBackend`（文件方法不变，
命令交给 `runtime/` 执行器，见 `010-command-execution.md`）。

`CompositeBackend` 本身不实现 `SandboxBackendProtocol`，因此 `execute` 是否可用取决于 default 后端：
纯文件模式（`GAI_EXECUTOR=off`）下 `execute` 会被 `FilesystemMiddleware` 过滤掉，不进工具列表。

## 验收

1. 智能体能在虚拟根 `/`（工作区）下创建、读取、编辑、删除文件与目录（目录递归删除），宿主机可见。
2. `read_file("../x")` 报 `Path traversal not allowed`；工作区外的绝对路径映射不出去。
3. `/memory/` 读写落在项目状态目录，`/global-memory/` 读写落在 `~/.gaca/memory/`；
   写 `/global-memory/SOUL.md` 被拒，写 `/global-memory/USER.md` 允许。
4. `sessions.db` 不在工作区内；`ls("/")` 只列工作区自身条目，不出现 `memory`、`global-memory`；
   两者仍可按虚拟路径 `/memory/`、`/global-memory/` 列出与读写。
5. `GAI_EXECUTOR=off` 时工具列表里没有 `execute`，文件工具行为与纯文件模式一致；
   默认（`host`）时 `execute` 在工作区根（真实路径）执行，文件产物同样落宿主机。
6. 显式传入 `backend` 时行为不变（不叠加记忆路由与权限）。
7. 命令输出超限时完整内容写入 `<state_dir>/logs/`，提示里的 `/logs/<文件名>` 可由 `read_file` 读到；
   工作区里不留下 `.gaca-*.log` 之类的临时文件。
