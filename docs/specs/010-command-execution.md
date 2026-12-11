# 010 命令执行

## 目标

让智能体在用户机器上真正执行命令（`npm install`、`npm create vite@latest`、`pytest`……），
文件仍写入宿主机工作区。跨 Windows / macOS / Linux，执行环境可插拔：

| 执行器 | 平台 | 命令形状 | workdir |
| --- | --- | --- | --- |
| `host` | 全平台 | Windows 用 `cmd`（`shell=True`），POSIX 用 `/bin/sh -c` | 工作区真实路径 |
| `wsl` | Windows | `wsl.exe [-d <distro>] -e bash -c "<base64 解码 | bash>"` | 宿主机 `D:\a\b` → `/mnt/d/a/b` |
| `docker` | 全平台（需 Docker） | `docker run --rm -u <uid:gid> -v <ws>:/workspace -w /workspace <image> sh -c ...` | `/workspace` |
| `lima` | 全平台（需 `limactl`） | `limactl shell <instance> -- bash -c "<base64 解码>"` | `GAI_LIMA_WORKDIR`，默认 `/home/agent/workspace` |
| `off` | — | 不装配 `execute`，退回纯文件读写 | — |

## 决策

| 决策点 | 选择 | 原因 |
| --- | --- | --- |
| 默认 | 开启，`GAI_EXECUTOR=auto` 统一选 `host` | 三平台一致；宿主机的 node/npm 通常可用。`off` 是逃生口 |
| 文件位置 | 留在宿主机工作区，执行环境映射该目录 | 与 `007` 一致：清理工作区不影响历史；不经容器搬家 |
| 后端形状 | `SandboxExecBackend(FilesystemBackend, SandboxBackendProtocol)` | 一次拿到「文件落宿主 + `execute` 工具出现」，且不触发 `_set_permissions()` 的 `NotImplementedError` |
| 命令路径 | 不改写命令，靠系统提示说明 workdir = 工作区根 | 正则改写 shell 字符串不可靠 |
| 审批 | `interrupt_on` + `is_dangerous()` 启发式 | 只对危险命令弹，不是每条都弹 |
| 非交互 | 系统提示写死 `--template vue` 等非交互参数 | 执行器无 PTY，`stdin=DEVNULL` |
| 输出回显 | 行增量经 LangGraph `custom` 流实时打到终端 | 模型仍一次性拿完整结果；长任务/安装过程可见，不必等结束 |
| 终止 | 超时与 Ctrl+C 都杀整个进程树（POSIX `killpg`，Windows `taskkill /F /T`） | 只杀顶层 `cmd.exe` 会残留子进程 |

## 分层

```
config ← runtime ← agents(sandbox.py / approval.py) ← cli
```

- `runtime/` 只依赖 `config`，**不 import `deepagents`**。
- deepagents 的 `SandboxExecBackend` 放 `agents/sandbox.py`；审批结构解析放 `agents/approval.py`。
- `cli/` 不直接 import `runtime`；执行器状态经 `AgentBundle.sandbox` 带回。

## 后端

`agents/sandbox.py::SandboxExecBackend`：

```python
class SandboxExecBackend(FilesystemBackend, SandboxBackendProtocol):
    def __init__(self, root_dir, *, executor, timeout=120, virtual_mode=True)
    def execute(self, command, *, timeout=None) -> ExecuteResponse
    async def aexecute(self, command, *, timeout=None)  # asyncio.to_thread
    def cancel(self) -> None        # CLI 的 Ctrl+C 路径调用，置位后执行线程终止进程树
    @property
    def id(self) -> str
```

- 文件方法全部沿用 `FilesystemBackend`，落到宿主机 `root_dir`。
- `supports_execution()` 因多继承而为 True → deepagents 不再过滤 `execute`，工具自动出现。
- 输出超过 `max_output_chars`（100_000）时截断，完整输出写到 `<state_dir>/logs/`（虚拟路径 `/logs/`），
  末尾提示文件名，智能体用 `read_file` 分段查看；工作区里不产生日志文件。
- `TimeoutExpired` 转成 `exit_code=124`；用户中断转成 `exit_code=130`，输出尾部注明「命令已被用户中断」。
- 执行中每行输出经 `get_stream_writer()` 推 `{"kind": "exec-output", "delta": line}`；
  未开 `custom` 流时 writer 是 no-op，命令结果不受影响。

## 执行器抽象

`runtime/executor.py`：

```python
@dataclass(frozen=True, slots=True)
class ExecResult:      output: str; exit_code: int; truncated: bool; cancelled: bool = False
@dataclass(frozen=True, slots=True)
class ExecutorStatus:  kind: str; workdir: str; detail: str
class Executor(Protocol):
    name: str; workdir: str
    def run(command, *, timeout, on_output=None, cancel_event=None) -> ExecResult
@dataclass(frozen=True, slots=True)
class ResolvedExecutor: executor: Executor | None; status: ExecutorStatus
def resolve_executor(settings, paths) -> ResolvedExecutor
```

`run_capture` 用 `Popen` + 单读线程按行收集，stderr 并入 stdout 保持真实时序；
主线程轮询 `proc.wait(0.1)`，同时检查 `cancel_event` 与 deadline：

- POSIX：`start_new_session=True`，`os.killpg(os.getpgid(pid), SIGKILL)`；
- Windows：`CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW`，`taskkill /F /T /PID <pid>`；
- 终止后把已读到的部分输出一并返回，不丢前半段日志。

探测规则：

- `GAI_EXECUTOR=off` → `executor=None`，`detail` 写明关闭原因。
- `auto` → `host`。
- 显式选择 `wsl` / `docker` / `lima` 时才做可用性检查（可执行文件存在、`docker info` 成功）；
  缺失则 `executor=None`，原因写进 `detail`，**不抛异常**——启动不因环境缺失中断。
- `host` 模式下 `detail` 附「已/未检测到 node/npm」。

## 编码约定

沿用 `docs/pitfalls.md` 的 Lima 条目，wsl 同理：

- `subprocess.run(..., encoding="utf-8", errors="replace", stdin=DEVNULL)`；
- Windows 上 `creationflags=CREATE_NO_WINDOW`；
- 远程命令体 base64 传输，避免引号、换行与 GBK 破坏；
- **host 执行器不能用 `bash`**：Windows 上 `bash.exe` 会静默转发到 WSL。host 用 `cmd` / `/bin/sh`。

## 系统提示（关键片段）

```
- 可以执行命令（`execute`），工作目录就是工作区根（真实路径：<workdir>），直接用相对路径，
  如 `npm install`、`pytest`。
- 文件工具里的虚拟路径 `/src/App.vue` 在 shell 里对应 `./src/App.vue`，不要写成 `/src/App.vue`。
- `/memory/`、`/global-memory/`、`/logs/` 在 shell 里不可达，用文件工具读写。
- 执行环境没有终端，不能交互。生成项目一律带非交互参数：
  - Vite：`npm create vite@latest my-app -- --template vue`
  - Next.js：`npx create-next-app@latest my-app --ts --eslint --app --no-src-dir --use-npm`
  - 其余脚手架同理；实在不确定时补 `</dev/null` 兜底。
- 安装依赖加 `--yes` / `-y`。
- 命令超时默认 120 秒；`npm install` 这类长任务传 `timeout=600`。
- 输出超过 10 万字符会被截断，完整内容由平台存到 `/logs/` 并给出文件名，用 `read_file` 分段查看。
  不要往工作区里重定向日志，也不要留 `.gaca-*.log` 这类临时文件。不要写 `/tmp`（不在工作区内，会被越界检测拦下）。
```

## 审批

`runtime/policy.py::is_dangerous(command, workdir) -> str | None` 命中时返回原因字符串：

- 黑名单：`rm -rf`、`rm -r`、`sudo`、`chmod`/`chown`、`dd`、`mkfs`、`shutdown`/`reboot`/`kill -9`、
  `git push`、`git reset --hard`、`git clean -fd`、`curl|wget ... | sh|bash`、`docker`、
  `choco/apt-get/brew install`；
- 越界写：命令里出现命中 `(^|\s)(/|[A-Za-z]:\\)` 的绝对路径且不在 workdir 之下。

`GAI_EXECUTE_APPROVAL=dangerous|always|never`：`always` 全弹、`never` 全放（逃生口）、`dangerous` 默认。

`interrupt_on` 的 `when` 谓词必须是纯函数（中断与恢复时各调一次，结果不一致会 `ValueError`）；
`is_dangerous` 只读字符串，天然满足。

## REPL 中断

- 审批中断在 `stream_mode=["messages","tools","custom"]` 下不作为流事件出现，只能靠
  `aget_state(config).interrupts` 读取；`custom` 那一项只承载命令输出的实时回显。
- 拒绝也走 `Command(resume={"decisions": [{type: "reject", ...}]})`，由 HITL 补一条失败的 `ToolMessage`，
  历史保持合法。
- 用户 Ctrl+C / Esc 取消审批时同样发 reject，并标记本轮 `pending_redo`。
- 生成过程中 Ctrl+C：先 `AgentBundle.execution.cancel()` 终止正在跑的进程树，再回退本轮；
  命令以 `exit_code=130` 结束，输出尾部标注「命令已被用户中断」。

## 会话库冲突

启用执行后 `supports_execution()` 为 True，`FilesystemMiddleware._set_permissions()` 要求所有权限路径
都落在 `CompositeBackend` 路由前缀内。`_protect_session_db()` 在 `GAI_SESSION_DB` 指回工作区时生成的
`/sessions.db` 不满足 → 启动直接失败并给出可操作提示（不做静默降级）。

## 验收

1. `GAI_EXECUTOR=off`：工具列表没有 `execute`，行为同今天（`007` 验收第 5 条仍成立）。
2. 默认启动：banner 出现 `host · <workdir>`；`/sandbox` 显示执行器、workdir、审批模式与 `detail`。
3. host：`node -v` 返回宿主版本；Windows 上 `uname -s` 若输出 `Linux` 说明误用了 WSL。
4. wsl：`/sandbox` 的 workdir 为 `/mnt/...`；`uname -a` 返回 Linux；产物落宿主机工作区。
5. docker：`/sandbox` 显示 `/workspace`；容器内以宿主 uid:gid 运行，产物属主正确。
6. lima：`/sandbox` 明确提示「实例内文件与宿主机不同步」。
7. 危险命令（`rm -rf`）弹审批；拒绝后命令不执行、会话继续可用。
8. 越界写（`/tmp/...`、`C:\temp\...`）弹审批并说明「路径不在工作区内」。
9. 生成项目时命令带非交互参数，`npm create vite` 不卡在菜单。
10. `GAI_SESSION_DB` 指回工作区 + 启用执行 → 启动失败并打印冲突提示，而不是 `NotImplementedError` 堆栈。
11. 执行 `python -c "import time; [print(i, flush=True) for i in range(3)]"`：终端逐行出现
    `│ 0`、`│ 1`、`│ 2`，而不是等命令结束才一次性出现；`--trace` 模式同样实时。
12. 执行 `python -c "import time; time.sleep(60)"` 后 Ctrl+C：命令立即结束、REPL 回退本轮、
    `/sandbox` 之后仍可用；Windows 上任务管理器无残留子进程。
13. 用 Vite 建项目：启动目录与工作区里不出现 `.gaca-create.log` / `.gaca-build.log` 之类的临时文件；
    输出超限时提示里的 `/logs/<文件名>` 能用 `read_file` 读到完整内容，宿主位置在 `<state_dir>/logs/`。
