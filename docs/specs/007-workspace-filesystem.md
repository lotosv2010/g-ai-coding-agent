# 007 工作区文件系统

## 目标

把 deepagents 内置的文件工具落到宿主机 `workspace/` 目录，让智能体直接读写其中真实的文件与子目录
（此前用 `StateBackend`，文件只存在图状态里，看不到磁盘）。

## 决策

| 决策点 | 选择 | 原因 |
| --- | --- | --- |
| 后端 | `FilesystemBackend(root_dir=<工作区>, virtual_mode=True)` | 只读工作区内的真实文件；`virtual_mode` 拒绝 `..`、`~` 与工作区外的绝对路径 |
| 工作区根 | `Settings.workspace_dir`（`GAI_WORKSPACE_DIR`，默认 `workspace`） | 相对路径按进程当前目录解析，与 `GAI_SESSION_DB` 规则一致；启动时自动创建 |
| 装配位置 | `build_agent()` 在 `backend=None` 时装配 | CLI 无需改动；显式传 `backend` 仍可覆盖 |
| 会话库保护 | `FilesystemPermission(operations=["read","write"], paths=[精确文件名…], mode="deny")` | 会话库默认就在 `workspace/` 里，禁止智能体删改自己的历史；不用通配符的原因见下 |

`delete` 可删文件，也可递归删除目录（deepagents 默认能力）。

会话库保护必须列**精确文件名**（`sessions.db` 及 `-wal` / `-shm` / `-journal` 旁路文件）：
deepagents 对首段含通配符的 deny 规则（如 `/sessions.db*`）按「可匹配任意位置」处理，
会连带拦掉工作区内所有目录删除。

工具清单沿用 deepagents 默认：`ls / read_file / write_file / edit_file / delete / glob / grep`。

`FilesystemBackend` 不实现 `SandboxBackendProtocol`，`execute` 调用直接返回
`Execution not available`。命令执行仍留待 P4 沙盒。

## 验收

1. 智能体能在 `workspace/` 下创建、读取、编辑、删除文件与目录（目录递归删除），宿主机可见。
2. `read_file("../x")` 报 `Path traversal not allowed`；`/etc/passwd` 等映射不到工作区外。
3. `ls` 不显示 `sessions.db*`，读写该文件被拒。
4. `execute` 返回 `Execution not available`，不执行宿主命令。
5. 显式传入 `backend` 时行为不变（不叠加工作区权限）。
