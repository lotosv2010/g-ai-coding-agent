"""斜杠命令解析：把 `/model xxx` 之类的一行输入拆成结构化命令。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

#: `none` 表示不是斜杠命令；`unknown` 表示斜杠命令但未识别。
CommandKind = Literal[
    "help",
    "exit",
    "model",
    "new",
    "resume",
    "memory",
    "skills",
    "agents",
    "exec",
    "mcp",
    "rag",
    "unknown",
    "none",
]


@dataclass(frozen=True)
class Command:
    """解析结果；`argument` 仅在 `/model` 时有意义。"""

    kind: CommandKind
    argument: str | None = None
    raw: str = ""


@dataclass(frozen=True)
class CommandSpec:
    """命令表的一行：`/` 菜单与帮助文本共用同一份定义。"""

    name: str
    usage: str
    summary: str


#: 顺序即 `/` 菜单与 `/help` 的展示顺序。
COMMANDS: tuple[CommandSpec, ...] = (
    CommandSpec("/model", "/model [名称]", "选择或切换模型"),
    CommandSpec("/resume", "/resume", "选择并恢复历史会话"),
    CommandSpec("/new", "/new", "新建会话（当前会话保留）"),
    CommandSpec("/memory", "/memory", "查看长期记忆占用与预算"),
    CommandSpec("/skills", "/skills [reload]", "查看已加载的技能；reload 重新读取"),
    CommandSpec("/agents", "/agents", "查看已加载的自定义子 Agent"),
    CommandSpec("/exec", "/exec", "查看命令执行环境与审批模式"),
    CommandSpec("/mcp", "/mcp", "查看 MCP 服务与工具"),
    CommandSpec("/rag", "/rag [问题]", "查看知识库配置或试检索"),
    CommandSpec("/help", "/help", "显示本帮助"),
    CommandSpec("/exit", "/exit", "退出（/quit 同效）"),
)


def parse_command(line: str) -> Command:
    """解析单行输入。

    - `""` 或非 `/` 开头 → `none`
    - `/exit`、`/quit` → `exit`
    - `/help` → `help`
    - `/model` → `model`（无参数时 `argument` 为 None）
    - `/new` → `new`，`/resume` → `resume`，`/memory` → `memory`
    - `/skills` → `skills`（带 `reload` 时 `argument` 为 `reload`）
    - `/agents` → `agents`（不支持参数，带参时由 REPL 提示用法）
    - `/exec` → `exec`，`/mcp` → `mcp`
    - `/rag` → `rag`（带问题时 `argument` 为问题文本）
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
    if normalized == "resume":
        return Command("resume", raw=text)
    if normalized == "memory":
        return Command("memory", raw=text)
    if normalized == "skills":
        return Command("skills", argument=argument, raw=text)
    if normalized == "agents":
        return Command("agents", argument=argument, raw=text)
    if normalized == "exec":
        return Command("exec", raw=text)
    if normalized == "mcp":
        return Command("mcp", raw=text)
    if normalized == "rag":
        return Command("rag", argument=argument, raw=text)
    return Command("unknown", raw=text)


def help_text() -> str:
    """按 `COMMANDS` 生成帮助文本，宽度按最长用法对齐。"""
    width = max(len(spec.usage) for spec in COMMANDS)
    lines = ["[bold]◆ 可用命令[/]"]
    for spec in COMMANDS:
        lines.append(f"  [cyan]{spec.usage:<{width}}[/]  {spec.summary}")
    return "\n".join(lines)


HELP_TEXT = help_text()
