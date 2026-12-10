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

`build_agent()` 默认装配 `FilesystemBackend(root_dir=Settings.workspace_dir, virtual_mode=True)`：
`ls / read_file / write_file / edit_file / delete / glob / grep` 直接读写宿主机 `workspace/` 下的真实文件。
虚拟路径以 `/` 为工作区根，`..`、`~` 与工作区外的绝对路径被拒绝。`execute` 不可用（无沙盒）。

`LocalShellBackend` 明确不用（任意命令）。P4 沙盒就绪后**不能只替换 `backend`**：沙盒后端实现了
`SandboxBackendProtocol`，而 `FilesystemMiddleware._set_permissions()` 在「后端可执行 + 权限规则未全部落在
`CompositeBackend` 路由前缀内」时直接抛 `NotImplementedError`，此时默认的会话库 deny 规则必然触发。
正确路径是用 `CompositeBackend` 把需保护路径路由到非执行后端，或把权限规则限定在路由前缀内。
详见 `007-workspace-filesystem.md` 与 `docs/pitfalls.md`。

## 待补充

- 权限：已实现 `FilesystemPermission(mode="deny")`（保护会话库）；`mode="interrupt"` 的人工审批未接入。
- 子 Agent：目前只有 deepagents 自动注入的 `general-purpose` 子 agent 与 `task` 工具，自定义 subagents 未接入。
- MCP 工具接入后的工具集与命名（`mcps/` 尚未落地）。
- skills 未接入。
- 会话压缩参数（当前沿用 deepagents 默认）。
- 验收标准。
