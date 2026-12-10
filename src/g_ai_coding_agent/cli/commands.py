"""斜杠命令解析：把 `/model xxx` 之类的一行输入拆成结构化命令。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

#: `none` 表示不是斜杠命令；`unknown` 表示斜杠命令但未识别。
CommandKind = Literal[
    "help", "exit", "model", "new", "sessions", "memory", "unknown", "none"
]


@dataclass(frozen=True)
class Command:
    """解析结果；`argument` 仅在 `/model` 时有意义。"""

    kind: CommandKind
    argument: str | None = None
    raw: str = ""


def parse_command(line: str) -> Command:
    """解析单行输入。

    - `""` 或非 `/` 开头 → `none`
    - `/exit`、`/quit` → `exit`
    - `/help` → `help`
    - `/model` → `model`（无参数时 `argument` 为 None）
    - `/new` → `new`，`/sessions` → `sessions`，`/memory` → `memory`
    - 其他 `/xxx` → `unknown`，`raw` 保留原输入
    """
    text = line.strip()
    if not text.startswith("/"):
        return Command("none", raw=text)

    name, _, rest = text[1:].partition(" ")
    argument: str | None = rest.strip() or None
    normalized = name.lower()

    if normalized in {"exit", "quit"}:
        return Command("exit", raw=text)
    if normalized == "help":
        return Command("help", raw=text)
    if normalized == "model":
        return Command("model", argument=argument, raw=text)
    if normalized == "new":
        return Command("new", raw=text)
    if normalized == "sessions":
        return Command("sessions", raw=text)
    if normalized == "memory":
        return Command("memory", raw=text)
    return Command("unknown", raw=text)


HELP_TEXT = """[bold]可用命令[/]
  [cyan]/model[/]          列出已配置的模型
  [cyan]/model <名称>[/]   切换到指定模型（别名或 provider:model）
  [cyan]/new[/]            新建会话（当前会话保留，可稍后 /sessions 切回）
  [cyan]/sessions[/]       列出历史会话并切换
  [cyan]/memory[/]         查看长期记忆文件占用与预算
  [cyan]/help[/]           显示本帮助
  [cyan]/exit[/]           退出（/quit 同效）"""
