"""CLI 入口 `gaca`：无子命令时进入交互式会话。

- `gaca`：首次运行自动走向导，之后直接进 REPL
- `gaca init`：重新配置（覆盖用户级 `~/.gaca/config.json`）
- `gaca --model <别名或 provider:model>`：以指定模型启动
- `gaca version`：打印版本号
"""

from __future__ import annotations

import asyncio
from typing import NoReturn

import typer

from g_ai_coding_agent.config import ConfigError, is_configured

from .render import print_error
from .repl import run_repl
from .wizard import run_wizard

app = typer.Typer(
    name="gaca",
    help="AI 编程智能体：本地编码 + 沙盒运行 + 持续部署",
    no_args_is_help=False,
    invoke_without_command=True,
)


@app.callback()
def main(
    ctx: typer.Context,
    model: str | None = typer.Option(
        None,
        "--model",
        "-m",
        help="模型别名或 provider:model；不带子命令时以该模型进入会话。",
    ),
) -> None:
    """不带子命令时启动交互式会话。"""
    if ctx.invoked_subcommand is not None:
        return

    try:
        configured = is_configured()
    except ConfigError as exc:
        _fail(f"{exc}\n运行 `gaca init` 重新配置。")

    if not configured and run_wizard() is None:
        _fail("尚未完成配置，无法启动会话。")

    asyncio.run(run_repl(model))


@app.command("init")
def init_command(
    reset: bool = typer.Option(False, "--reset", help="忽略已有配置，从零开始重新配置。"),
) -> None:
    """编辑已有配置；未配置或 `--reset` 时走完整向导。"""
    run_wizard(force_full=reset)


@app.command()
def version() -> None:
    """打印版本号。"""
    from importlib.metadata import version as pkg_version

    typer.echo(pkg_version("g-ai-coding-agent"))


def _fail(message: str) -> NoReturn:
    print_error(message)
    raise typer.Exit(code=1)
