"""CLI 入口 `gaca`：无子命令时进入交互式会话。

- `gaca`：首次运行自动走向导，之后直接进 REPL（总是新会话，`/resume` 接回历史）
- `gaca init`：重新配置（覆盖用户级 `~/.gaca/config.json`）
- `gaca --model <别名或 provider:model>`：以指定模型启动
- `gaca -w <目录>`：把该目录作为工作区（默认就是启动目录）
- `gaca --trace`：逐步打印智能体的工作过程（步骤、工具调用与结果）
- `gaca mcp`：管理第三方 MCP 服务（add / list / get / remove / help）
- `gaca kb`：管理百炼知识库（list / status / upload / create / add / rm-doc / rm）
- `gaca version`：打印版本号
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import MethodType
from typing import Any, NoReturn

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

from .kb import kb_app
from .mcp import mcp_app
from .render import Spinner, package_version, print_error
from .wizard import run_wizard

#: Typer 的 context_settings 不向子命令下传，每个 `@app.command` 都要单独带上。
HELP_OPTS = {"help_option_names": ["-h", "--help"]}

#: click / typer 内置选项的说明是硬编码英文，这里换成中文。
_OPTION_HELP = {
    "--install-completion": "为当前 shell 安装自动补全。",
    "--show-completion": "显示当前 shell 的自动补全脚本，便于复制或自定义安装。",
}
_HELP_OPTION_HELP = "显示帮助并退出。"


def _command_base(command: Any) -> Any:
    """实例所属的 `Command` 基类。

    Typer 0.29 自带一份 vendored click，`typer.Typer` 生成的命令不是外层
    `click.Command` 的实例，直接调用外层基类会走错 `_param_memo` 分支。
    """
    return next(cls for cls in type(command).__mro__ if cls.__name__ == "Command")


def _localized_help_option(self: Any, ctx: Any) -> Any:
    """`--help` 由 click 惰性生成，只能替换生成方法来改它的说明。"""
    option = _command_base(self).get_help_option(self, ctx)
    if option is not None:
        option.help = _HELP_OPTION_HELP
    return option


def _localize(command: Any) -> None:
    for param in command.params:
        for opt in param.opts:
            if opt in _OPTION_HELP:
                param.help = _OPTION_HELP[opt]
    command.get_help_option = MethodType(_localized_help_option, command)
    for sub in getattr(command, "commands", {}).values():
        _localize(sub)


_original_get_command = typer.main.get_command


def _localized_get_command(typer_instance: typer.Typer) -> Any:
    """包住 `typer.main.get_command`：click 命令只在这一刻生成，补丁也在这里落下。"""
    command = _original_get_command(typer_instance)
    _localize(command)
    return command


typer.main.get_command = _localized_get_command

app = typer.Typer(
    name="gaca",
    help="终端里的编码智能体：直接读写你的项目、执行命令、检索知识库",
    no_args_is_help=False,
    invoke_without_command=True,
    context_settings=HELP_OPTS,
)


def _print_version(value: bool) -> None:
    if value:
        typer.echo(package_version())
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
        help="工作区目录（智能体可写的根）；缺省为启动目录（当前目录）。"
        "指定后该目录同时作为项目根与工作区。",
        file_okay=False,
        dir_okay=True,
        resolve_path=False,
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
    # 子命令（如 `gaca -w DIR mcp list`）也要按 `-w` 定位项目根：
    # 项目级配置与 `.gaca/` 覆盖提示都跟着它走；只设根，不建目录。
    if workspace is not None:
        set_project_root(workspace.expanduser().resolve())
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

    # REPL 及其依赖（deepagents、供应商 SDK）导入要数秒：先起等待指示再导入，
    # 否则这段时间终端完全没反馈。
    spinner = Spinner()
    spinner.start("Loading agent…")
    try:
        from .repl import run_repl

        asyncio.run(run_repl(model, paths=paths, trace=trace, spinner=spinner))
    finally:
        spinner.stop()


@app.command("init", context_settings=HELP_OPTS)
def init_command(
    reset: bool = typer.Option(False, "--reset", help="忽略已有配置，从零开始重新配置。"),
) -> None:
    """编辑已有配置；未配置或 `--reset` 时走完整向导。"""
    run_wizard(force_full=reset)


app.add_typer(mcp_app, name="mcp")
app.add_typer(kb_app, name="kb")


@app.command(context_settings=HELP_OPTS)
def version() -> None:
    """打印版本号。"""
    typer.echo(package_version())


def _fail(message: str) -> NoReturn:
    print_error(message)
    raise typer.Exit(code=1)
