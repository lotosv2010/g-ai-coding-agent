"""`python -m g_ai_coding_agent`：等价于 `gaca`，供 IDE 以模块方式启动调试。

`pyproject.toml` 的入口指向 `cli.main:app`，而 `main.py` 末尾没有 `if __name__ == "__main__"`，
`python -m g_ai_coding_agent.cli.main` 会因警告而静默退出。这里做一层转发，既有入口行为不变。
"""

from __future__ import annotations

from g_ai_coding_agent.cli.main import app

if __name__ == "__main__":
    app()
