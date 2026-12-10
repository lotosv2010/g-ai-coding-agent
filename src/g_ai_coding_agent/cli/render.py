"""终端渲染：统一 Console、欢迎面板、错误提示与模型列表。"""

from __future__ import annotations

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

#: 主输出（stdout）；提示语也用同一个 Console，保证顺序。
console = Console()

#: 错误单独走 stderr，便于脚本区分。
error_console = Console(stderr=True)


def print_banner(model_label: str) -> None:
    """启动时的欢迎面板。"""
    console.print(
        Panel(
            "[bold]输入问题开始对话[/]\n"
            "[dim]斜杠命令：/model 切换模型 · /help 查看帮助 · /exit 退出[/]",
            title="gaca",
            subtitle=model_label,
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
