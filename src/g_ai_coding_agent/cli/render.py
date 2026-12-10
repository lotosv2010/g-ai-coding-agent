"""终端渲染：统一 Console、欢迎页、错误提示与模型列表。"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as pkg_version
from pathlib import Path
from typing import TYPE_CHECKING

from rich.console import Console
from rich.spinner import SPINNERS
from rich.status import Status
from rich.table import Table
from rich.text import Text

if TYPE_CHECKING:
    from g_ai_coding_agent.agents import MemoryStatus

#: 主输出（stdout）；提示语也用同一个 Console，保证顺序。
console = Console()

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


def print_banner(model_label: str, *, workspace: Path | None = None) -> None:
    """启动时的欢迎页：左侧图标，右侧三行——版本、模型、工作区。"""
    info = Text()
    info.append("gaca", style="bold cyan")
    info.append(f" v{package_version()}", style="dim")
    info.append("\n")
    info.append(model_label, style="bold")
    info.append(" · API Usage Billing", style="dim")
    if workspace is not None:
        info.append("\n")
        info.append(str(workspace), style="dim")

    grid = Table.grid(padding=(0, 2))
    grid.add_column(no_wrap=True, vertical="middle")
    grid.add_column(overflow="fold", vertical="middle")
    grid.add_row(_BANNER_ICON, Text.assemble("\n", info, "\n"))

    console.print()
    console.print(grid)
    console.print()


def print_info(message: str) -> None:
    console.print(message, style="dim")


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
    error_console.print(message, style="bold red")


def print_models(models: dict[str, str], current: str) -> None:
    """列出已配置的模型别名；空表时给出使用提示。"""
    if not models:
        console.print("[yellow]未配置模型列表。[/]")
        console.print("[dim]运行 `gaca init` 添加模型，或直接输入 `/model provider:model`。[/]")
        console.print(f"当前模型：[bold]{current}[/]")
        return

    table = Table(title="可用模型", show_header=False, box=None, padding=(0, 2))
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
            ("已恢复会话", "cyan"),
            (f" · {format_local_time(updated_at)}", "dim"),
            (f" · {model or '未知模型'}", "dim"),
            (f" · {count} 条消息", "dim"),
        )
    )
    console.print(Text(f"  {head}", style="dim"))


def print_tool_start(name: str, detail: str = "") -> None:
    """工具调用开始：一行 dim，避免和模型回复混在一起。"""
    line = Text("  * ", style="dim")
    line.append(name, style="cyan")
    if detail:
        line.append(f"  {detail}", style="dim")
    console.print(line)


def print_tool_error(name: str, message: str) -> None:
    error_console.print(Text(f"  ! {name}: {message}", style="yellow"))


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

    table = Table(title="长期记忆（全局 / 项目）", box=None, padding=(0, 2))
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
            f"项目记忆：{project_memory} · 本会话使用启动时的快照，"
            "/new 或重启后重读",
            style="dim",
        )
    )


def format_local_time(iso_utc: str) -> str:
    """把 `SessionMeta` 的 UTC ISO 时间转成本地 `%m-%d %H:%M`；解析失败原样返回。"""
    try:
        moment = datetime.fromisoformat(iso_utc)
    except ValueError:
        return iso_utc
    if moment.tzinfo is None:
        return moment.strftime("%m-%d %H:%M")
    return moment.astimezone().strftime("%m-%d %H:%M")
