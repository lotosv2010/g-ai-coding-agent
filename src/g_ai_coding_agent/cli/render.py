"""终端渲染：统一 Console、欢迎页、错误提示与模型列表。"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator, Sequence
from datetime import datetime
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as pkg_version
from pathlib import Path
from typing import TYPE_CHECKING

from rich.console import Console
from rich.markdown import Markdown
from rich.segment import Segment, Segments
from rich.spinner import SPINNERS
from rich.status import Status
from rich.table import Table
from rich.text import Text

from g_ai_coding_agent.config import user_config_path

from .redact import mask_args, mask_url
from .terminal import can_encode

if TYPE_CHECKING:
    from g_ai_coding_agent.agents import (
        ExecutorStatus,
        MemoryStatus,
        SkillEntry,
        SubAgentEntry,
    )
    from g_ai_coding_agent.mcps import McpToolHandle
    from g_ai_coding_agent.rag import RagClient, RagResult

#: 主输出（stdout）；提示语也用同一个 Console，保证顺序。
console = Console()

def _icon(emoji: str, fallback: str) -> str:
    """优先用 emoji；旧 Windows 控制台按 GBK 输出，emoji 编码不了时退回等价符号。"""
    return emoji if can_encode(emoji) else fallback


#: 过程行图标。emoji 在 GBK 控制台上会抛 `UnicodeEncodeError`，按终端编码自动降级。
ICON_STEP = _icon("✨", "◆")
ICON_CALL = _icon("🔧", "→")
ICON_SEARCH = _icon("📚", "→")
ICON_OK = _icon("✅", "√")
ICON_FAIL = _icon("❌", "×")
ICON_DONE = _icon("🎉", "★")
ICON_REPLY = _icon("💬", "…")
ICON_INFO = "·"
ICON_NOTE = "·"
ICON_USER = _icon("🧑", "●")
ICON_MODEL = "◆"
ICON_PATH = "■"
ICON_EXEC = "▲"
ICON_THINK = _icon("🧠", "…")

#: 检索类工具：调用行用「📚 检索知识」而不是「🔧 工具」。
_SEARCH_TOOLS = {"grep", "glob", "ls", "read_file", "web_search"}

#: 错误单独走 stderr，便于脚本区分。
error_console = Console(stderr=True)

#: 等待指示：逐帧旋转的竖线，字形在行内垂直居中，换帧时文字位置不抖。
SPINNERS["gaca-spin"] = {"interval": 120, "frames": ["|", "/", "-", "\\"]}

#: 欢迎页左侧图标：纯 ASCII，宽度统一 10 列。
#: 不能用 `╭─╮│◆` 这类框线字符——它们虽然能编码进 GBK，但旧控制台按双宽渲染，
#: Rich 却按单宽计算，线条会错位。
_BANNER_ICON = Text.from_markup(
    "[cyan] +-------+[/]\n"
    "[cyan] |[/] [cyan]+---+[/] [cyan]|[/]\n"
    "[cyan] |[/] [cyan]|[/] [bright_cyan]*[/] [cyan]|[/] [cyan]|[/]\n"
    "[cyan] |[/] [cyan]+---+[/] [cyan]|[/]\n"
    "[cyan] +-------+[/]"
)


def package_version() -> str:
    """包版本号；未安装（直接跑源码）时退回 `dev`。"""
    try:
        return pkg_version("g-ai-coding-agent")
    except PackageNotFoundError:
        return "dev"


def print_banner(
    model_label: str,
    *,
    workspace: Path | None = None,
    exec_status: ExecutorStatus | None = None,
) -> None:
    """启动时的欢迎页：左侧图标，右侧三行——版本、模型、工作区（+ 执行环境）。"""
    info = Text()
    info.append("gaca", style="bold cyan")
    info.append(f" v{package_version()}", style="dim")
    info.append("\n")
    info.append(f"{ICON_MODEL} ", style="cyan")
    info.append(model_label, style="bold")
    info.append(" · API Usage Billing", style="dim")
    if workspace is not None:
        info.append("\n")
        info.append(f"{ICON_PATH} ", style="cyan")
        info.append(str(workspace), style="dim")
    # 未启用执行（off 或环境不可用）时不加这行，保持原来的三行欢迎页。
    if exec_status is not None and exec_status.workdir and exec_status.kind != "off":
        info.append("\n")
        info.append(f"{ICON_EXEC} ", style="cyan")
        info.append(f"执行 {exec_status.kind} · {exec_status.workdir}", style="dim")

    grid = Table.grid(padding=(0, 2))
    grid.add_column(no_wrap=True, vertical="middle")
    grid.add_column(overflow="fold", vertical="middle")
    grid.add_row(_BANNER_ICON, Text.assemble("\n", info, "\n"))

    console.print()
    console.print(grid)
    console.print()


def print_event(
    icon: str,
    label: str = "",
    body: str = "",
    *,
    icon_style: str = "bold cyan",
    label_style: str = "bold",
    body_style: str = "dim",
    indent: int = 0,
) -> None:
    """一行带图标的过程输出：`图标 标签  正文`，各段独立着色。"""
    line = Text(" " * indent)
    line.append(icon, style=icon_style)
    if label:
        line.append(" " + label, style=label_style)
    if body:
        line.append(" " if not label else "  ", style=body_style)
        line.append(body, style=body_style)
    console.print(line)


def print_info(message: str) -> None:
    print_event(ICON_INFO, body=message, icon_style="dim", indent=0)


#: rich 渲染列表时写死的项目符号 U+2022；GBK（旧 Windows 控制台）编码不了。
_BULLET = "•"
_BULLET_FALLBACK = "-"

#: 代码围栏起始行：0-3 个空格缩进，反引号或波浪线至少三个。
_FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})")


def print_markdown(text: str) -> None:
    """把一段 Markdown 渲染到终端。

    rich 的列表项目符号是硬编码的 `•`，GBK 控制台写出去会抛
    `UnicodeEncodeError`，这种环境下降级成 `-` 再输出。
    """
    renderable = Markdown(text)
    if can_encode(_BULLET):
        console.print(renderable)
        return
    console.print(Segments(_downgrade(console.render(renderable, console.options))))


def encodable_text(text: str) -> str:
    """把当前控制台编码不了的字符替换成 `?`。

    旧版 Windows 控制台按 GBK 输出，模型偶尔会吐 emoji 或罕见符号；
    Rich 直接写会抛 `UnicodeEncodeError` 打断整轮。整串先试一次，
    失败才逐字符替换。
    """
    encoding = console.encoding or "utf-8"
    try:
        text.encode(encoding)
        return text
    except (LookupError, UnicodeEncodeError):
        pass
    out: list[str] = []
    for char in text:
        try:
            char.encode(encoding)
        except (LookupError, UnicodeEncodeError):
            out.append("?")
        else:
            out.append(char)
    return "".join(out)


def chunk_text(chunk: object) -> str:
    """模型增量里的正文：兼容 `str` 与内容块列表两种 `content` 形态。"""
    content = getattr(chunk, "content", "")
    if isinstance(content, str):
        return content
    parts: list[str] = []
    for block in content or []:
        if isinstance(block, str):
            parts.append(block)
        elif isinstance(block, dict) and block.get("type") in {"text", "text_delta"}:
            parts.append(str(block.get("text", "")))
    return "".join(parts)


#: 思考块类型：Anthropic 协议用 thinking(_delta)，LangChain 归一化后用 reasoning。
_THINKING_KINDS = {
    "thinking": "thinking",
    "thinking_delta": "thinking",
    "reasoning": "reasoning",
    "reasoning_delta": "reasoning",
}


def chunk_reasoning(chunk: object) -> str:
    """模型增量里的思考内容。

    OpenAI 兼容（DeepSeek-R1 等）把思考增量放在
    `additional_kwargs["reasoning_content"]`；Anthropic 协议是 `content` 里的
    `thinking` / `thinking_delta` 块。优先取内容块，避免适配层同时给出两者时重复。
    """
    content = getattr(chunk, "content", "")
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if not isinstance(block, dict):
                continue
            kind = _THINKING_KINDS.get(str(block.get("type")))
            if kind == "thinking":
                parts.append(str(block.get("thinking") or ""))
            elif kind == "reasoning":
                parts.append(str(block.get("reasoning") or block.get("text") or ""))
        if parts:
            return "".join(parts)

    additional = getattr(chunk, "additional_kwargs", None)
    if isinstance(additional, dict):
        for key in ("reasoning_content", "reasoning"):
            value = additional.get(key)
            if isinstance(value, str) and value:
                return value
    return ""


#: 思考段标题；只含 ASCII 与常用汉字，GBK 可编码。
_THINK_HEADER = f"{ICON_THINK} 思考"


class ReasoningStream:
    """把思考增量即时写成灰色文本，与正式回答区分。

    思考内容不走 Markdown：它常包含没写完的 `**`、编号和表格片段，
    逐块渲染只会闪烁；这里按增量直接写，只做编码兜底。
    """

    def __init__(
        self,
        *,
        header: str = _THINK_HEADER,
        on_activity: Callable[[], None] | None = None,
    ) -> None:
        self._header = header
        self._on_activity = on_activity
        self._active = False
        self._line_open = False

    def feed(self, text: str) -> None:
        if not text:
            return
        if not self._active:
            self._active = True
            if self._on_activity is not None:
                self._on_activity()
            console.print(Text(self._header, style="dim italic"))
        text = encodable_text(text)
        console.print(text, style="dim", end="", highlight=False)
        self._line_open = not text.endswith("\n")

    def finish(self) -> None:
        """思考段结束；正文接管前补一个换行，避免挤在同一行。"""
        if not self._active:
            return
        if self._line_open:
            console.print()
        self._active = False
        self._line_open = False


def _downgrade(segments: Iterable[Segment]) -> Iterator[Segment]:
    for segment in segments:
        if segment.text and _BULLET in segment.text:
            yield Segment(segment.text.replace(_BULLET, _BULLET_FALLBACK), segment.style)
        else:
            yield segment


class MarkdownStream:
    """增量文本按行渲染：兼顾流式延迟与 Markdown 样式。

    逐 token 直接打印只能看到 `**粗体**`、列表和表格的源码；这里按行消费：

    - 普通段落行凑齐一个换行就单独渲染，长回答不必等到整段写完；
    - 代码围栏整块等闭合后再渲染，避免半截代码被当成正文；
    - 表格、列表、引用与缩进代码成组渲染，单行拆开会让 rich 丢掉结构
      （表格会退化成一条条带竖线的段落）；
    - 列表/表格下面紧跟的说明行（没有空行分隔）跟随当前组，保持同一块。
    """

    def __init__(self, emit: Callable[[str], None] = print_markdown) -> None:
        self._emit = emit
        self._buffer = ""
        self._block: list[str] = []
        self._group: str | None = None
        self._fence: str | None = None

    def feed(self, text: str) -> None:
        self._buffer += text
        while (newline := self._buffer.find("\n")) != -1:
            line = self._buffer[:newline]
            self._buffer = self._buffer[newline + 1 :]
            self._on_line(line)

    def flush(self) -> None:
        """收尾：剩余文本（可能还没等到换行）作为最后一块渲染。"""
        if self._buffer:
            self._block.append(self._buffer)
            self._buffer = ""
        self._emit_block()
        self._fence = None

    def _on_line(self, line: str) -> None:
        in_fence = self._fence is not None
        self._fence = _advance_fence(self._fence, line)

        if in_fence:
            # 围栏内的空行是代码的一部分，不能当块边界。
            self._block.append(line)
            if self._fence is None:
                self._emit_block()
            return
        if self._fence is not None:
            # 围栏开始行：先收尾前面的段落，再整块攒代码。
            self._emit_block()
            self._block.append(line)
            return
        if not line.strip():
            self._emit_block()
            return

        kind = _line_group(line)
        if kind is None:
            # 没有空行分隔的续行（列表项的缩进段落、表格下的说明）跟随当前组。
            if self._group is not None:
                self._block.append(line)
                return
            # 普通段落行：立刻单独渲染，缩短长回答的首字延迟。
            self._emit_block()
            self._emit(line)
            return

        if self._group is not None and kind != self._group:
            self._emit_block()
        self._group = kind
        self._block.append(line)

    def _emit_block(self) -> None:
        block = "\n".join(self._block).strip()
        self._block.clear()
        self._group = None
        if block:
            self._emit(block)


#: 需要成组渲染的行：表格、列表、引用、缩进代码。
_TABLE_RE = re.compile(r"^\s*\|")
_LIST_RE = re.compile(r"^\s*(?:[-*+]|\d{1,9}[.)])\s+")
_QUOTE_RE = re.compile(r"^\s*>\s?")
_INDENT_RE = re.compile(r"^(?: {4}|\t)")


def _line_group(line: str) -> str | None:
    if _TABLE_RE.match(line):
        return "table"
    if _LIST_RE.match(line):
        return "list"
    if _QUOTE_RE.match(line):
        return "quote"
    if _INDENT_RE.match(line):
        return "code"
    return None


def _advance_fence(fence: str | None, line: str) -> str | None:
    """跟踪代码围栏状态；同种标记出现即视为开/关。"""
    match = _FENCE_RE.match(line)
    if match is None:
        return fence
    marker = match.group(1)[0]
    if fence is None:
        return marker
    return None if marker == fence else fence


class Spinner:
    """终端忙碌指示：旋转的线条 + 文案，只在交互终端显示。

    可反复 start/stop：打印文字前先 stop，避免与 Live 刷新抢同一行。
    """

    def __init__(self) -> None:
        self._status: Status | None = None

    def start(self, text: str) -> None:
        if not console.is_terminal:
            return
        renderable = Text(text, style="red")
        if self._status is not None:
            self._status.update(renderable)
            return
        self._status = Status(
            renderable,
            console=console,
            spinner="gaca-spin",
            spinner_style="bold red",
        )
        self._status.start()

    def stop(self) -> None:
        if self._status is None:
            return
        self._status.stop()
        self._status = None


def print_error(message: str) -> None:
    error_console.print(Text.assemble((f"{ICON_FAIL} ", "bold red"), (message, "bold red")))


def print_models(models: dict[str, str], current: str) -> None:
    """列出已配置的模型别名；空表时给出使用提示。"""
    if not models:
        console.print("[yellow]未配置模型列表。[/]")
        console.print("[dim]运行 `gaca init` 添加模型，或直接输入 `/model provider:model`。[/]")
        console.print(f"当前模型：[bold]{current}[/]")
        return

    table = Table(
        title=f"{ICON_STEP} 可用模型", show_header=False, box=None, padding=(0, 2)
    )
    table.add_column(style="cyan", no_wrap=True)
    table.add_column(style="dim")
    for name, target in sorted(models.items()):
        marker = "→" if name == current else " "
        table.add_row(f"{marker} {name}", target)
    console.print(table)
    console.print(f"[dim]当前模型：{current}；切换用 `/model <名称>`[/]")


def print_session_banner(
    preview: str,
    *,
    updated_at: str,
    model: str,
    count: int,
) -> None:
    """续接已有会话时的一行摘要。"""
    head = preview or "（空会话）"
    console.print(
        Text.assemble(
            (f"{ICON_STEP} ", "bold cyan"),
            ("已恢复会话", "cyan"),
            (f" · {format_local_time(updated_at)}", "dim"),
            (f" · {model or '未知模型'}", "dim"),
            (f" · {count} 条消息", "dim"),
        )
    )
    console.print(Text(f"  {head}", style="dim"))


def tool_line(name: str, detail: str = "") -> Text:
    """工具调用行：`图标 标签  名称  入参`；检索类工具单独用 📚 检索知识。"""
    icon, label = (ICON_SEARCH, "检索知识") if name in _SEARCH_TOOLS else (ICON_CALL, "工具")
    line = Text()
    line.append(f"{icon} ", style="cyan")
    line.append(label, style="bold")
    line.append(f" {name}", style="bold cyan")
    if detail:
        line.append(f"  {detail}", style="dim")
    return line


def print_tool_start(name: str, detail: str = "") -> None:
    """工具调用开始：`🔧 工具 名称  入参`，与模型回答分开。"""
    console.print(tool_line(name, detail))


def print_tool_error(name: str, message: str) -> None:
    error_console.print(
        Text.assemble(
            (f"{ICON_FAIL} ", "bold red"),
            (name, "red"),
            (f": {message}", "dim red"),
        )
    )


#: 命令执行输出前缀：竖线缩进，与智能体正文区分。
_EXEC_PREFIX = "│ "


def print_exec_output(text: str) -> None:
    """命令执行的实时输出行：灰色、单行截断，长输出不会把终端刷乱。"""
    console.print(
        Text(
            _EXEC_PREFIX + encodable_text(text.rstrip("\r\n")),
            style="dim",
            no_wrap=True,
            overflow="ellipsis",
        )
    )


def print_incomplete_turn() -> None:
    print_info("上次会话在生成中途退出，先继续未完成的那一轮。")


def print_session_persist_hint(detail: str) -> None:
    """降级到内存 checkpointer 时提示会话不会跨进程保存。"""
    print_info(f"会话不会跨进程保存（{detail}），退出即丢失。")


def print_memory_status(
    rows: Sequence[MemoryStatus],
    *,
    project_memory: Path,
    global_memory: Path,
    enabled: bool,
) -> None:
    """`/memory`：两层记忆文件的字符数、预算与截断状态。"""
    if not enabled:
        print_info("长期记忆已关闭（GAI_MEMORY_ENABLED=false）。")
        return
    if not rows:
        print_info("没有可注入的记忆文件。")
        return

    table = Table(title=f"{ICON_STEP} 长期记忆（全局 / 项目）", box=None, padding=(0, 2))
    table.add_column("文件", style="cyan", no_wrap=True)
    table.add_column("字符", justify="right")
    table.add_column("预算", justify="right", style="dim")
    table.add_column("状态")
    for row in rows:
        if not row.exists:
            state = Text("未创建", style="dim")
            chars = "-"
        elif row.truncated:
            state = Text("截断", style="yellow")
            chars = str(row.chars)
        else:
            state = Text("正常", style="green")
            chars = str(row.chars)
        name = row.path.rsplit("/", 1)[-1]
        table.add_row(f"{row.label}  {name}", chars, str(row.limit), state)
    console.print(table)
    console.print(
        Text(
            f"全局记忆：{global_memory}",
            style="dim",
        )
    )
    console.print(
        Text(
            f"项目记忆：{project_memory} · 本会话使用启动时的快照，/new 或重启后重读",
            style="dim",
        )
    )


def print_exec_status(status: ExecutorStatus | None, *, approval: str) -> None:
    """`/exec`：执行器、工作目录、审批模式与不可用原因。"""
    if status is None or status.kind == "off":
        console.print(
            Text.assemble((f"{ICON_EXEC} ", "bold cyan"), ("命令执行", "bold"), (" · 关闭", "yellow"))
        )
        if status is not None and status.detail:
            console.print(Text(status.detail, style="dim"))
        console.print(
            Text(
                "文件工具仍可用。要启用：设 GAI_EXECUTOR=host（或 docker）。",
                style="dim",
            )
        )
        return
    if not status.workdir:
        console.print(
            Text.assemble(
                (f"{ICON_EXEC} ", "bold cyan"),
                ("命令执行", "bold"),
                (f" · {status.kind} 不可用", "yellow"),
            )
        )
        console.print(Text(status.detail, style="dim"))
        return

    console.print(
        Text.assemble(
            (f"{ICON_EXEC} ", "bold cyan"),
            ("命令执行", "bold"),
            (f" · {status.kind}", "cyan"),
        )
    )
    console.print(Text(f"工作目录：{status.workdir}", style="dim"))
    mode = {
        "dangerous": "危险命令先确认",
        "always": "每条命令都确认",
        "never": "不确认（GAI_EXECUTE_APPROVAL=never）",
    }.get(approval, approval)
    console.print(Text(f"审批：{mode}", style="dim"))
    if status.detail:
        console.print(Text(status.detail, style="dim"))


def print_skills(
    entries: Sequence[SkillEntry],
    *,
    errors: Sequence[str] = (),
    user_skills: Path,
    project_skills: Path,
) -> None:
    """`/skills`：已加载技能的名称、来源与描述；加载告警原样列出。"""
    console.print(
        Text.assemble(
            (f"{ICON_STEP} ", "bold cyan"),
            ("技能", "bold"),
            (f" · {len(entries)} 个" if entries else " · 未加载到", "cyan" if entries else "yellow"),
        )
    )
    if entries:
        table = Table(box=None, padding=(0, 2), show_header=True, header_style="dim")
        table.add_column("技能", style="cyan", no_wrap=True)
        table.add_column("来源", no_wrap=True)
        table.add_column("说明")
        for entry in entries:
            table.add_row(entry.name, entry.label, entry.description)
        console.print(table)
    else:
        console.print(
            Text(f"新建：在 {user_skills} 下建一个子目录，放 SKILL.md（含 name / description）。", style="dim")
        )
    for error in errors:
        console.print(Text(error, style="yellow"))
    console.print(
        Text(f"来源目录：{user_skills}（用户）、{project_skills}（项目）。改完用 /skills reload 重读。", style="dim")
    )


def print_agents(
    entries: Sequence[SubAgentEntry],
    *,
    warnings: Sequence[str] = (),
    user_agents: Path,
    project_agents: Path,
) -> None:
    """`/agents`：本次装配加载的自定义子 Agent 与加载告警。"""
    console.print(
        Text.assemble(
            (f"{ICON_STEP} ", "bold cyan"),
            ("子 Agent", "bold"),
            (
                f" · {len(entries)} 个" if entries else " · 未加载到",
                "cyan" if entries else "yellow",
            ),
        )
    )
    if entries:
        table = Table(box=None, padding=(0, 2), show_header=True, header_style="dim")
        table.add_column("子 Agent", style="cyan", no_wrap=True)
        table.add_column("来源", no_wrap=True)
        table.add_column("工具", overflow="fold")
        table.add_column("说明")
        for entry in entries:
            table.add_row(entry.name, entry.label, _agent_tools(entry), entry.description)
        console.print(table)
    else:
        console.print(
            Text(
                f"新建：在 {user_agents} 下建 <name>.md（frontmatter 含 name / description，正文即提示词）。",
                style="dim",
            )
        )
    for warning in warnings:
        console.print(Text(warning, style="yellow"))
    console.print(
        Text(
            f"来源目录：包内 subagents/（内置）、{user_agents}（用户）、{project_agents}（项目）；"
            "默认另有内置 general-purpose。定义在装配时编译，改完需重启或 /model 重建。",
            style="dim",
        )
    )


def _agent_tools(entry: SubAgentEntry) -> str:
    """工具列：未声明就是继承父的全部工具；声明为空即「非内置工具全清」。"""
    if entry.tools is None:
        return "继承全部"
    return "、".join(entry.tools) if entry.tools else "仅文件工具全量"


def print_mcp_servers(
    servers: dict[str, object],
    *,
    enabled: bool,
    note: str | None = None,
) -> None:
    """`gaca mcp list`：名称 / 类型 / 目标 / 状态；只读配置，不连接服务。"""
    if not servers:
        console.print(
            Text.assemble(
                (f"{ICON_STEP} ", "bold cyan"), ("MCP 服务", "bold"), (" · 未配置", "yellow")
            )
        )
        console.print(
            Text("添加：`gaca mcp add <名称> <命令或地址>`，如 `gaca mcp add files npx -y pkg`。", style="dim")
        )
        if note:
            console.print(Text(note, style="dim"))
        return

    state = "已启用" if enabled else "未启用"
    table = Table(
        title=f"{ICON_STEP} MCP 服务 · {len(servers)} 个 · {state}",
        box=None,
        padding=(0, 2),
    )
    table.add_column("名称", style="cyan", no_wrap=True)
    table.add_column("类型", no_wrap=True)
    table.add_column("目标", overflow="fold")
    table.add_column("状态", no_wrap=True)
    for name, server in servers.items():
        table.add_row(
            name,
            _mcp_kind(server),
            _mcp_target(server),
            Text("启用" if enabled else "未启用", style="green" if enabled else "yellow"),
        )
    console.print(table)
    console.print(Text(f"配置文件：{user_config_path()}", style="dim"))
    if note:
        console.print(Text(note, style="dim"))


def _mcp_kind(server: object) -> str:
    """连接方式：远程按 `transport` 或 url 判定，其余视为本地进程。"""
    if not isinstance(server, dict):
        return "?"
    if server.get("url"):
        return str(server.get("transport") or "http")
    return "stdio"


def _mcp_target(server: object) -> str:
    """一行展示启动命令或服务地址。"""
    if not isinstance(server, dict):
        return str(server)
    if server.get("url"):
        # 地址里的 ?key=… 是密钥，`gaca mcp list` 会被截图/贴到聊天里。
        return mask_url(str(server["url"]))
    command = str(server.get("command") or "")
    args = server.get("args") or []
    if isinstance(args, str):
        args = args.split()
    masked = mask_args([str(arg) for arg in args])
    return " ".join([command, *masked]) if masked else command


def print_mcp_status(
    handle: McpToolHandle,
    *,
    servers: dict[str, object],
    enabled: bool,
) -> None:
    """`/mcp`：MCP 开关、各服务与其工具、连接状态。"""
    names = ", ".join(servers) if servers else "无"
    if not enabled:
        console.print(
            Text.assemble((f"{ICON_STEP} ", "bold cyan"), ("MCP 服务", "bold"), (" · 未启用", "yellow"))
        )
        console.print(Text(f"已配置 {len(servers)} 个：{names}", style="dim"))
        console.print(
            Text("启用：`gaca init` → MCP 工具；或 `gaca mcp add` 添加服务时自动开启。", style="dim")
        )
        return

    if not servers:
        console.print(
            Text.assemble(
                (f"{ICON_STEP} ", "bold cyan"), ("MCP 服务", "bold"), (" · 已启用，未配置服务", "yellow")
            )
        )
        console.print(Text("添加：运行 `gaca mcp add <名称> <命令或地址>`。", style="dim"))
        return

    if handle.error:
        console.print(
            Text.assemble(
                (f"{ICON_FAIL} ", "bold red"), ("MCP 服务", "bold"), (" · 启动失败", "yellow")
            )
        )
        console.print(Text(f"已配置 {len(servers)} 个：{names}", style="dim"))
        console.print(Text(handle.error, style="dim"))
        return

    console.print(
        Text.assemble(
            (f"{ICON_EXEC} ", "bold cyan"),
            ("MCP 服务", "bold"),
            (f" · {len(servers)} 个", "cyan"),
        )
    )
    for server in servers:
        tools = handle.tool_names.get(server, ())
        if tools:
            state = Text(f"{ICON_OK} 已连接 · {len(tools)} 个工具", style="green")
        elif reason := handle.failed.get(server):
            state = Text(f"{ICON_FAIL} 无工具 · {reason}", style="yellow")
        else:
            state = Text(f"{ICON_FAIL} 无工具", style="yellow")
        console.print(Text.assemble((f"  {server} ", "cyan"), state))
        if tools:
            console.print(Text("    " + " · ".join(tools), style="dim"))
    console.print(Text(f"共 {len(handle.tools)} 个工具", style="dim"))


def print_rag_status(
    client: RagClient | None,
    *,
    enabled: bool,
    problem: str | None = None,
) -> None:
    """`/rag`：知识库开关、业务空间、检索服务与别名表；不发网络请求。"""
    if not enabled:
        console.print(
            Text.assemble(
                (f"{ICON_STEP} ", "bold cyan"), ("知识库", "bold"), (" · 未启用", "yellow")
            )
        )
        console.print(
            Text(
                "启用：配置文件写入 ragEnabled / ragApiKey / ragWorkspaceId / ragAgentId，"
                "或设同名 GAI_RAG_* 环境变量。",
                style="dim",
            )
        )
        return

    if client is None:
        console.print(
            Text.assemble(
                (f"{ICON_FAIL} ", "bold red"), ("知识库", "bold"), (" · 配置不完整", "yellow")
            )
        )
        if problem:
            console.print(Text(problem, style="dim"))
        console.print(
            Text(
                "需要：rag_api_key、rag_workspace_id、rag_agent_id"
                "（检索服务实例 ID，形如 aid-…，不是知识库 ID）。",
                style="dim",
            )
        )
        return

    console.print(
        Text.assemble(
            (f"{ICON_EXEC} ", "bold cyan"), ("知识库", "bold"), (" · 已启用", "cyan")
        )
    )
    console.print(Text(f"业务空间：{client.workspace_id}", style="dim"))
    console.print(Text(f"检索服务：{client.agent_id}", style="dim"))
    console.print(Text(f"endpoint：{client.endpoint}", style="dim"))
    console.print(Text(f"超时：{client.timeout:g}s", style="dim"))

    if not client.knowledge_bases:
        console.print(
            Text(
                "知识库别名：未配置（kb_search 留空 knowledge_base 时检索该服务绑定的全部知识库）",
                style="dim",
            )
        )
    else:
        table = Table(box=None, padding=(0, 2))
        table.add_column("别名", style="cyan", no_wrap=True)
        table.add_column("pipeline_id")
        for alias, pipeline_id in client.knowledge_bases.items():
            table.add_row(alias, pipeline_id)
        console.print(table)
    console.print(Text("MCP：工具经本地 MCP 服务 rag 提供（每会话一个子进程）", style="dim"))
    console.print(Text("试检索：/rag <问题>", style="dim"))


def print_rag_result(result: RagResult) -> None:
    """`/rag <问题>`：按与 `kb_search` 完全相同的格式打印命中片段。"""
    from g_ai_coding_agent.rag import format_rag_result

    console.print(Text(format_rag_result(result)))


def format_local_time(iso_utc: str) -> str:
    """把 `SessionMeta` 的 UTC ISO 时间转成本地 `%m-%d %H:%M`；解析失败原样返回。"""
    try:
        moment = datetime.fromisoformat(iso_utc)
    except ValueError:
        return iso_utc
    if moment.tzinfo is None:
        return moment.strftime("%m-%d %H:%M")
    return moment.astimezone().strftime("%m-%d %H:%M")
