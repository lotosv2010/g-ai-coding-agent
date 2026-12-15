"""系统提示词模板：随包分发的 Markdown，用户可用 `~/.gaca/prompts/<name>.md` 覆盖。

对外只有两个函数：

- `load(name)`：先看用户覆盖，再读包内 `<name>.md`；文件缺失或为空时逐级回退。
- `render(text, **values)`：把 `{{key}}` 显式替换成对应值。

**不要**改成 `str.format()`：模板是可编辑文本，正文里的 `{`（JSON 片段、代码示例）
会被当成占位符并抛 `KeyError`。这也是 MCP / 知识库两段用 `"\n"` 拼接而不是塞进
`system.md` 的原因——用户文案里的花括号不会进入替换流程。

占位符一览：`system.md` 用 `{{execution}}`，`execution.md` 用 `{{workdir}}`，
`memory.md` 用 `{{agent_memory}}`（deepagents 的 `MemoryMiddleware` 只校验
`{agent_memory}` 这个子串是否出现，双花括号同样满足）。

模板文件必须 UTF-8 无 BOM；`load()` 顺手剥掉 BOM，避免手改后首行标签失效。
"""

from __future__ import annotations

import logging
from importlib.resources import files

from g_ai_coding_agent.config.paths import user_config_dir

__all__ = ["PROMPTS_DIR_NAME", "load", "render"]

logger = logging.getLogger(__name__)

#: 用户覆盖目录名（`~/.gaca/prompts/`）。
PROMPTS_DIR_NAME = "prompts"

#: 挑掉手改文件常见的首尾 BOM 与空白。
_BOM = "﻿"


def _builtin(name: str) -> str:
    """读包内模板；`importlib.resources` 保证 wheel / zip 安装下也能找到。"""
    return files(__name__).joinpath(f"{name}.md").read_text(encoding="utf-8")


def user_prompts_dir():
    """用户覆盖目录 `~/.gaca/prompts/`；`/prompts` 展示与用户实操都指向这里。"""
    return user_config_dir() / PROMPTS_DIR_NAME


def load(name: str) -> str:
    """读取模板：`~/.gaca/prompts/<name>.md` 优先，其次包内同名文件。

    用户文件读取失败或内容为空时静默回退到内置版本——模板坏了不该让智能体起不来。
    """
    override = user_prompts_dir() / f"{name}.md"
    try:
        if override.is_file():
            text = override.read_text(encoding="utf-8").lstrip(_BOM).strip()
            if text:
                return text
            logger.warning("提示词覆盖文件为空，改用内置版本：%s", override)
    except OSError as exc:
        logger.warning("提示词覆盖文件不可读，改用内置版本：%s（%s）", override, exc)
    return _builtin(name).lstrip(_BOM).strip()


def render(text: str, **values: object) -> str:
    """把 `{{key}}` 替换成对应值；没有对应值的占位符原样保留。"""
    for key, value in values.items():
        text = text.replace("{{" + key + "}}", str(value))
    return text
