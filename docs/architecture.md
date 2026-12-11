# 架构

## 分层

```
            ┌──────────────────────────────┐
            │            cli               │
            └──────────────┬───────────────┘
                           │
            ┌──────────────▼───────────────┐
            │           agents             │
            └───┬────────┬────────┬────────┘
                │        │        │
     ┌──────────▼──┐ ┌───▼────┐ ┌─▼──────┐
     │ toolkits /  │ │  mcps  │ │ tools  │
     │   tools     │ └───┬────┘ └────────┘
     └──────┬──────┘     │
            │            ▼  (HTTP / stdio)
     ┌──────▼──────┐ ┌─────────────┐
     │   runtime   │ │  servers    │  ← 独立进程
     └──────┬──────┘ └─────────────┘
            │
     ┌──────▼──────┐
     │  config     │
     └─────────────┘
```

依赖只能自上而下，`config` 不依赖任何业务模块。

项目要求见 `docs/requirements.md`。

## 边界

- `runtime/` 是唯一知道 Lima / `limactl` 细节的地方。
- `servers/` 不 import `agents/`、`mcps/`、`cli/`。
- `mcps/` 只负责「连上服务 + 拿到工具列表」，不含业务逻辑；`gaca mcp` 的增删查改在 `cli/mcp.py`。命令行只读写配置，不在这里做连接。
- `agents/` 是唯一 import `deepagents` 的地方（`assembly.py`、`memory.py` 与 `sandbox.py`），外部一律经 `build_agent()` 拿图；`cli/` 不直接 import `deepagents`。
- `tools/memory.py` 只做笔记 IO 与 `remember` 工具，不 import `deepagents`；`agents/memory.py` 负责记忆布局、预算与中间件；`cli/` 只经 `agents/__init__.py` 读状态。
- 会话状态（消息与图状态）由 `agents/sessions.py` 的 checkpointer 承载，CLI 只持有 `thread_id`；
  工作区文件是宿主机真实文件，记忆位于 `~/.gaca` 下，两者都不进入图状态。

## 三阶段对应

| 阶段 | 主要模块 |
| --- | --- |
| 辅助编程 | `agents/` `toolkits/` `tools/` |
| 代码运行 | `runtime/` `servers/vm.py` `mcps/vm.py` |
| 持续集成 | `servers/faas.py` `deploy/` |
