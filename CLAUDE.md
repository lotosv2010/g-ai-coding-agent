# g-ai-coding-agent 仓库规则

## 分层依赖（严格单向，禁止反向 import）

```
config ← llm / runtime ← tools / toolkits / mcps ← agents ← cli
```

`servers` 是独立进程，Agent 侧只能通过 `mcps` 访问，不得 import 服务端实现。
`rag/` 是百炼知识库共享业务库，只依赖 `config`，被 `servers/rag.py` 与 `cli/` 复用。

## 命名

- 一个服务一个模块：`servers/<name>.py` + `mcps/<name>.py`
- 工具函数用 `@tool` 装饰，入参用 Pydantic 模型
- 子 Agent 定义放 `.claude/agents/<role>.md`
- 规格文档放 `docs/specs/<编号>-<主题>.md`，先写规格再写码

## 实现约定

- 实现需求时不在 `tests/` 下新增测试文件。
- 优先选择最简洁的实现方案，能复用框架能力就不自己造。
- 尽量使用 deep agents / LangChain / LangGraph 已有的方法、工具和组件。

## 禁止

- 不得在 Agent 代码里直接 subprocess 调 `limactl`，统一走 `runtime/lima.py`
- 不得使用 `PythonREPLTool`（无沙盒的逃逸口），执行统一走 sandbox execute
- 不得把 `.env` 内容写进代码或文档
- 不得让 Agent 写入工作区（`RuntimePaths.workspace_root`）以外的本地路径

## 已知坑

编码中踩过的非显而易见问题见 `docs/pitfalls.md`。

## 提交

- 格式：`类型(范围): 描述`，如 `feat(llm): 新增 provider 注册表`
- 类型：feat / fix / refactor / docs / test / chore
