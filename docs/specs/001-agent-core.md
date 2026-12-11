# 001 智能体核心

## 目标

用 `create_deep_agent` 装配一个可读代码、可改代码、可调用 MCP 工具的编码智能体。

## 装配入口

`agents/assembly.py::build_agent()`，CLI 与后续子 Agent 都经此拿图，不直接 import `deepagents`：

```python
bundle = build_agent(name=None, checkpointer=saver, settings=settings)
bundle.agent    # CompiledStateGraph
bundle.label    # "provider:model"
```

## 输入输出契约

```python
config = {"configurable": {"thread_id": <uuid7>}}   # thread_id 即会话键
async for mode, payload in bundle.agent.astream(
    {"messages": [HumanMessage(content=line)]},
    config=config,
    stream_mode=["messages", "tools"],
    durability="sync",
): ...
```

- 输入：`{"messages": [...]}`；续接中断的一轮用 `astream(None, config)`。
- 输出：多模式产出 `(mode, payload)`；`messages` 需三重过滤（见 `006-session-memory.md`）。
- 会话状态：消息与子 agent 状态落 checkpointer，`thread_id` 不变则历史延续；工作区文件落宿主机
  `workspace/`，不占图状态（见 `006-session-memory.md`、`007-workspace-filesystem.md`）。

## 后端

`build_agent()` 默认装配 `_WorkspaceBackend`：default 后端是
`FilesystemBackend(root_dir=Settings.workspace_dir, virtual_mode=True)`
（`ls / read_file / write_file / edit_file / delete / glob / grep` 直接读写宿主机 `workspace/` 下的真实文件，
虚拟路径以 `/` 为工作区根，`..`、`~` 与工作区外的绝对路径被拒绝），另有 `/memory/`、`/global-memory/`
两条路由指向宿主状态目录（见 `008-memory.md`）。

**命令执行**：默认启用，default 后端换成 `SandboxExecBackend`
（`FilesystemBackend + SandboxBackendProtocol` 双继承，与 deepagents 自带的 `LocalShellBackend` 同形），
`execute` 工具因此出现在工具列表，命令交给 `runtime/` 的执行器（`host` / `wsl` / `docker` / `lima`，
默认 `host`），文件方法仍读写宿主机真实文件。危险命令经 HITL `interrupt_on` 审批；`GAI_EXECUTOR=off`
退回纯文件模式。执行器与映射规则见 `010-command-execution.md`。

启用执行时**仍不能只替换 `backend`**：`FilesystemMiddleware._set_permissions()` 在「后端可执行 +
权限规则未全部落在 `CompositeBackend` 路由前缀内」时抛 `NotImplementedError`。因此
`build_agent()` 在检测到会话库落回工作区（`_protect_session_db()` 非空）时直接启动失败并提示
移出工作区或设 `GAI_EXECUTOR=off`，不做静默降级。`SOUL.md` 的 deny 规则落在
`/global-memory/` 路由内，不受影响。详见 `007-workspace-filesystem.md` 与 `docs/pitfalls.md`。

## 系统提示词

`_BASE_SYSTEM_PROMPT` 定义在 `agents/assembly.py`，两种模式（有/无 `execute`）都由它 `format()` 派生；
MCP 段在 `format()` 之后拼接。

- 目录列表用树状结构（`├──` / `└──`）逐行展示，不照抄工具返回的列表 repr，也不压成一行。
- `ls` 一次只列一层；需要看子目录时再调用一次，不要虚构深层结构。

## 待补充

- 权限：`FilesystemPermission(mode="deny")` 保护会话库与 `SOUL.md`；`execute` 已接入 HITL 审批
  （`interrupt_on`，默认只对危险命令弹，见 `010-command-execution.md`）。
- 子 Agent：目前只有 deepagents 自动注入的 `general-purpose` 子 agent 与 `task` 工具，自定义 subagents 未接入。
- MCP 工具接入后的工具集与命名（`mcps/` 尚未落地）。
- skills 未接入。
- 会话压缩参数（当前沿用 deepagents 默认）。
- 验收标准。
