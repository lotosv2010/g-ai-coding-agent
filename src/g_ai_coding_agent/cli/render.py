"""终端渲染：统一 Console、欢迎面板、错误提示与模型列表。"""

from __future__ import annotations

from datetime import datetime

from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

#: 主输出（stdout）；提示语也用同一个 Console，保证顺序。
console = Console()

#: 错误单独走 stderr，便于脚本区分。
error_console = Console(stderr=True)


def print_banner(model_label: str, *, session: str | None = None) -> None:
    """启动时的欢迎面板；`session` 为会话 id 时附在副标题上。"""
    subtitle = model_label if not session else f"{model_label} · 会话 {session}"
    console.print(
        Panel(
            "[bold]输入问题开始对话[/]\n"
            "[dim]斜杠命令：/model 切换模型 · /new 新会话 · /sessions 历史会话"
            " · /help 帮助 · /exit 退出[/]",
            title="gaca",
            subtitle=subtitle,
            border_style="cyan",
            padding=(0, 2),
        )
    )


def print_info(message: str) -> None:
    console.print(message, style="dim")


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


def format_local_time(iso_utc: str) -> str:
    """把 `SessionMeta` 的 UTC ISO 时间转成本地 `%m-%d %H:%M`；解析失败原样返回。"""
    try:
        moment = datetime.fromisoformat(iso_utc)
    except ValueError:
        return iso_utc
    if moment.tzinfo is None:
        return moment.strftime("%m-%d %H:%M")
    return moment.astimezone().strftime("%m-%d %H:%M")
