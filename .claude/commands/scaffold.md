---
description: 按分层生成空目录
---

在 `src/g_ai_coding_agent/` 下为模块 `$ARGUMENTS` 生成：

- `__init__.py`
- `tests/test_<模块名>.py`（空壳，含一个 `test_placeholder`）
- `docs/specs/<编号>-<模块名>.md`（标题 + `## 待补充`）

生成前先确认该模块在分层图里的位置，不要新建反向依赖。
