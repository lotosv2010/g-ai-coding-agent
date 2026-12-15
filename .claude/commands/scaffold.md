---
description: 按分层生成空模块
---

在 `src/g_ai_coding_agent/` 下为模块 `$ARGUMENTS` 生成：

- `__init__.py`（一句话说明职责，包含设计上必须守住的约束）

生成前先确认该模块在分层图里的位置，不要新建反向依赖。
不新增 `tests/` 下的测试文件（仓库规则），设计决策写进 docstring。
