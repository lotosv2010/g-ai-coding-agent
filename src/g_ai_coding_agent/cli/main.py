"""CLI 入口 `gaca`：无子命令时进入交互式会话。

- `gaca`：首次运行自动走向导，之后直接进 REPL
- `gaca init`：重新配置（覆盖用户级 `~/.gaca/config.json`）
- `gaca --model <别名或 provider:model>`：以指定模型启动
- `gaca -w <目录>`：把该目录作为工作区（默认就是启动目录）
- `gaca --new`：忽略最近一次会话，开新会话
- `gaca --trace`：逐步打印智能体的工作过程（步骤、工具调用与结果）
- `gaca migrate`：把旧版落在工作区里的会话库与记忆搬到 `~/.gaca`
- `gaca version`：打印版本号
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import NoReturn

import typer

from g_ai_coding_agent.config import (
    ConfigError,
    RuntimePaths,
    Settings,
    get_settings,
    is_configured,
    resolve_runtime_paths,
    set_project_root,
)

from .migrate import run_migrate
from .render import print_error
from .repl import run_repl
from .wizard import run_wizard

#: Typer 的 context_settings 不向子命令下传，每个 `@app.command` 都要单独带上。
HELP_OPTS = {"help_option_names": ["-h", "--help"]}

app = typer.Typer(
    name="gaca",
    help="AI 编程智能体：本地编码 + 沙盒运行 + 持续部署",
    no_args_is_help=False,
    invoke_without_command=True,
    context_settings=HELP_OPTS,
)


def _package_version() -> str:
    from importlib.metadata import version as pkg_version

    return pkg_version("g-ai-coding-agent")


def _print_version(value: bool) -> None:
    if value:
        typer.echo(_package_version())
        raise typer.Exit()


def _prepare(workspace: Path | None) -> tuple[Settings, RuntimePaths]:
    """按 `--workspace` 定位项目根，再一次性解析全部运行时路径。

    `set_project_root()` 必须早于 `get_settings()`：项目级配置与项目状态目录都跟着
    项目根走；单例已缓存时要 `cache_clear()` 才会重读。
    """
    project_root = (workspace or Path.cwd()).expanduser().resolve()
    set_project_root(project_root)
    get_settings.cache_clear()
    settings = get_settings()
    return settings, resolve_runtime_paths(settings=settings, workspace_arg=workspace)


@app.callback()
def main(
    ctx: typer.Context,
    model: str | None = typer.Option(
        None,
        "--model",
        "-m",
        help="模型别名或 provider:model；不带子命令时以该模型进入会话。",
    ),
    # B008：ruff 只对 `Path` 注解的 typer.Option 误报，其余类型不报。
    workspace: Path | None = typer.Option(  # noqa: B008
        None,
        "--workspace",
        "-w",
        help="工作区目录（智能体可写的根）；缺省为启动目录本身。指定后该目录就是工作区。",
        file_okay=False,
        dir_okay=True,
        resolve_path=False,
    ),
    new: bool = typer.Option(
        False,
        "--new",
        help="不续接最近一次会话，直接开新会话。",
    ),
    trace: bool = typer.Option(
        False,
        "--trace",
        help="逐步打印智能体的工作过程（步骤、工具调用与结果）。",
    ),
    version: bool = typer.Option(
        False,
        "--version",
        "-v",
        callback=_print_version,
        is_eager=True,
        help="打印版本号并退出。",
    ),
) -> None:
    """不带子命令时启动交互式会话。"""
    if ctx.invoked_subcommand is not None:
        return

    _settings, paths = _prepare(workspace)
    ctx.obj = paths

    try:
        configured = is_configured()
    except ConfigError as exc:
        _fail(f"{exc}\n运行 `gaca init` 重新配置。")

    if not configured and run_wizard() is None:
        _fail("尚未完成配置，无法启动会话。")

    asyncio.run(run_repl(model, paths=paths, start_new=new, trace=trace))


@app.command("init", context_settings=HELP_OPTS)
def init_command(
    reset: bool = typer.Option(False, "--reset", help="忽略已有配置，从零开始重新配置。"),
) -> None:
    """编辑已有配置；未配置或 `--reset` 时走完整向导。"""
    run_wizard(force_full=reset)


@app.command("migrate", context_settings=HELP_OPTS)
def migrate_command(
    # B008：ruff 只对 `Path` 注解的 typer.Option 误报，其余类型不报。
    workspace: Path | None = typer.Option(  # noqa: B008
        None,
        "--workspace",
        "-w",
        help="工作区目录（智能体可写的根）；缺省为启动目录本身。指定后该目录就是工作区。",
        file_okay=False,
        dir_okay=True,
        resolve_path=False,
    ),
) -> None:
    """把旧版落在工作区里的 `sessions.db` 与 `memory/` 搬到 `~/.gaca`。"""
    _settings, paths = _prepare(workspace)
    run_migrate(paths)


@app.command(context_settings=HELP_OPTS)
def version() -> None:
    """打印版本号。"""
    typer.echo(_package_version())


def _fail(message: str) -> NoReturn:
    print_error(message)
    raise typer.Exit(code=1)
