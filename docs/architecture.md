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
- `mcps/` 只负责「连上服务 + 拿到工具列表」，不含业务逻辑。
- `agents/` 是唯一 import `deepagents` 的地方，外部一律经 `build_agent()` 拿图；`cli/` 不直接 import `deepagents`。
- 会话状态（消息、工作区文件）由 `agents/sessions.py` 的 checkpointer 承载，CLI 只持有 `thread_id`。

## 三阶段对应

| 阶段 | 主要模块 |
| --- | --- |
| 辅助编程 | `agents/` `toolkits/` `tools/` |
| 代码运行 | `runtime/` `servers/vm.py` `mcps/vm.py` |
| 持续集成 | `servers/faas.py` `deploy/` |
