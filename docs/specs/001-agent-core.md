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
- 会话状态（消息、`files`）整体落在 checkpointer 里，`thread_id` 不变则历史延续。

## 后端

`build_agent()` 默认装配 `FilesystemBackend(root_dir=Settings.workspace_dir, virtual_mode=True)`：
`ls / read_file / write_file / edit_file / delete / glob / grep` 直接读写宿主机 `workspace/` 下的真实文件。
虚拟路径以 `/` 为工作区根，`..`、`~` 与工作区外的绝对路径被拒绝。`execute` 不可用（无沙盒）。

`LocalShellBackend` 明确不用（任意命令）。P4 沙盒就绪后只替换 `backend` 参数。详见 `007-workspace-filesystem.md`。

## 待补充

- 中间件清单（工具错误处理、权限）
- MCP 工具接入后的工具集与命名
- 子 Agent 定义与职责切分
- 会话压缩参数（当前沿用 deepagents 默认）
- 验收标准
