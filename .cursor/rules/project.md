# Cursor 规则

与 `CLAUDE.md` 保持一致，摘录约束部分。

## 分层依赖

```
config ← llm / runtime ← tools / toolkits / mcps ← agents ← cli
```

严格单向，禁止反向 import。`servers/` 是独立进程，Agent 侧只能经 `mcps/` 访问。

## 硬约束

- 不得直接 `subprocess` 调 `wsl.exe`，统一走 `runtime/wsl.py`。
- 不得使用无沙盒的代码执行工具。
- 不得把 `.env` 内容写进代码、文档或测试。
- Agent 可写路径限定在 `workspace/`。
- 新建服务必须成对出现：`servers/<name>.py` + `mcps/<name>.py`。

## 风格

- Python 3.13，类型标注齐全，行宽 100。
- 工具入参用 Pydantic 模型，不用裸 dict。
- 注释用中文，解释「为什么」而不是「做了什么」。
