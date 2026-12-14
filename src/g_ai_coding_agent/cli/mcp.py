"""`gaca mcp`：管理用户级 `~/.gaca/config.json` 里的第三方 MCP 服务。

只做增删查，不连接服务——连接状态与工具列表在会话里用 `/mcp` 看。
服务结构沿用 Claude Desktop 的 `mcpServers`，校验统一走 `mcps.check_mcp_server`。
规格见 `docs/specs/012-mcp-cli.md`。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, NoReturn

import typer

from g_ai_coding_agent.config import (
    ConfigError,
    GacaConfig,
    load_scope_config,
    project_config_path,
    save_config,
    user_config_path,
)
from g_ai_coding_agent.mcps import check_mcp_server

from .redact import mask_mapping
from .render import console, print_error, print_info, print_mcp_servers

__all__ = ["mcp_app", "with_mcp_servers"]

#: 与 `main.HELP_OPTS` 相同；Typer 的 context_settings 不向子命令下传。
HELP_OPTS = {"help_option_names": ["-h", "--help"]}

#: 显式指定的连接方式；缺省时按地址推断。
TRANSPORTS = ("stdio", "http", "sse")

#: 以这两个前缀开头的目标地址按远程服务处理。
_REMOTE_PREFIXES = ("http://", "https://")

#: `gaca mcp -h` 末尾的用法示例。Typer 的 rich 帮助把 epilog 渲染在最后，
#: 所以这里不用方括号——rich 会把它当标记吞掉。
EXAMPLES = """\
示例:
  # 添加远程 HTTP 服务:
  gaca mcp add sentry https://mcp.sentry.dev/mcp

  # 远程服务带认证请求头:
  gaca mcp add corridor https://app.corridor.dev/api/mcp -H "Authorization: Bearer xxx"

  # 添加本地进程并注入环境变量（-- 之后是启动命令及其参数）:
  # 本地进程请钉版本并加 -y，@latest 首次运行要现下载，容易连接失败。
  gaca mcp add playwright -e API_KEY=xxx -- npx -y @playwright/mcp@0.0.87

  # 显式声明连接方式（缺省按地址推断）:
  gaca mcp add legacy https://example.com/sse -t sse
"""


def with_mcp_servers(
    cfg: GacaConfig, servers: dict[str, Any], *, enable: bool | None = None
) -> GacaConfig:
    """写回 MCP 服务表；`enable` 非空时同时改启用开关。"""
    data = cfg.model_dump(exclude_none=True)
    data["mcp_servers"] = servers
    if enable is not None:
        data["mcp_enabled"] = enable
    return GacaConfig.model_validate(data)


mcp_app = typer.Typer(
    name="mcp",
    help="管理第三方 MCP 服务（写入用户级配置）。",
    epilog=EXAMPLES,
    no_args_is_help=True,
    context_settings=HELP_OPTS,
)


@mcp_app.command("add", context_settings=HELP_OPTS)
def add_command(
    name: str = typer.Argument(..., help="服务名：字母或数字开头，可含下划线、点、短横线。"),
    target: str = typer.Argument(..., help="本地进程的启动命令，或远程服务的地址。"),
    # B008：Typer 的写法就是「默认值即声明」，ruff 对 `list[...] | None` 一律误报。
    args: list[str] | None = typer.Argument(None, help="传给启动命令的参数（仅 stdio）。"),  # noqa: B008
    transport: str | None = typer.Option(
        None,
        "--transport",
        "-t",
        help="连接方式：stdio / http / sse；缺省按地址推断（http(s):// 视为远程）。",
    ),
    env: list[str] | None = typer.Option(  # noqa: B008
        None, "--env", "-e", help="本地进程的环境变量，`键=值`，可重复。"
    ),
    header: list[str] | None = typer.Option(  # noqa: B008
        None,
        "--header",
        "-H",
        help="远程服务的请求头，`键=值` 或 `键: 值`，可重复。",
    ),
    cwd: str | None = typer.Option(None, "--cwd", help="本地进程的工作目录。"),
) -> None:
    """添加一个 MCP 服务；添加后自动开启 MCP。"""
    kind = _resolve_transport(target, transport)
    server = _build_server(
        name,
        kind,
        target,
        args or [],
        _parse_kv(env or [], "-e/--env"),
        _parse_kv(header or [], "-H/--header"),
        cwd,
    )
    error = check_mcp_server(name, server)
    if error:
        _fail(error)

    cfg = _load_user()
    servers = dict(cfg.mcp_servers or {})
    if name in servers:
        _fail(f"MCP 服务 {name} 已存在；先 `gaca mcp remove {name}` 再添加。")
    servers[name] = server
    path = _save_user(with_mcp_servers(cfg, servers, enable=True))
    print_info(f"已添加 MCP 服务 {name}（{kind}）并开启 MCP。")
    _print_saved(path)


@mcp_app.command("list", context_settings=HELP_OPTS)
def list_command() -> None:
    """列出已配置的 MCP 服务（只读配置，不连接服务）。"""
    cfg = _load_user()
    print_mcp_servers(
        cfg.mcp_servers or {},
        enabled=bool(cfg.mcp_enabled),
        note=_project_override_note(),
    )
    if cfg.rag_enabled and "rag" not in (cfg.mcp_servers or {}):
        print_info("内置服务 rag 由 ragEnabled 自动接入，不在此表（`/mcp` 可看连接状态）。")


@mcp_app.command("get", context_settings=HELP_OPTS)
def get_command(
    name: str = typer.Argument(..., help="服务名。"),
) -> None:
    """打印一个 MCP 服务的配置；密钥、请求头与 URL 查询串已遮罩。"""
    cfg = _load_user()
    servers = cfg.mcp_servers or {}
    if name not in servers:
        _fail(f"没有名为 {name} 的 MCP 服务；运行 `gaca mcp list` 查看已有服务。")
    console.print_json(data=mask_mapping(servers[name]))
    print_info(f"敏感值已遮罩，完整值见 {user_config_path()}")
    state = "已启用" if cfg.mcp_enabled else "未启用"
    print_info(f"{name} · MCP {state}")
    note = _project_override_note()
    if note:
        print_info(note)


@mcp_app.command("remove", context_settings=HELP_OPTS)
def remove_command(
    name: str = typer.Argument(..., help="服务名。"),
) -> None:
    """删除一个 MCP 服务；删空时自动关闭 MCP。"""
    cfg = _load_user()
    servers = dict(cfg.mcp_servers or {})
    if name not in servers:
        _fail(f"没有名为 {name} 的 MCP 服务；运行 `gaca mcp list` 查看已有服务。")
    del servers[name]
    enable = cfg.mcp_enabled
    if not servers and enable is not False:
        enable = False
        print_info("最后一个服务已删除，MCP 已自动关闭。")
    path = _save_user(with_mcp_servers(cfg, servers, enable=enable))
    print_info(f"已删除 MCP 服务 {name}。")
    _print_saved(path)


@mcp_app.command("help", context_settings=HELP_OPTS)
def help_command(
    ctx: typer.Context,
    command: str | None = typer.Argument(None, help="子命令名；缺省打印整组帮助。"),
) -> None:
    """打印命令组或某个子命令的帮助。"""
    parent = ctx.parent
    if parent is None:  # pragma: no cover - 只会在被当作顶层命令调用时发生
        typer.echo(ctx.get_help())
        return
    commands = getattr(parent.command, "commands", {}) or {}
    sub = commands.get(command or "")
    if command is None or sub is None:
        if command is not None:
            print_error(f"未知子命令：{command}")
        typer.echo(parent.get_help())
        if command is not None:
            raise typer.Exit(code=1)
        return
    # 用父上下文派生子上下文：usage 才会显示 `gaca mcp add`，而不是 `gaca mcp help add`。
    sub_ctx = type(parent)(sub, info_name=command, parent=parent)
    typer.echo(sub.get_help(sub_ctx))


def _resolve_transport(target: str, transport: str | None) -> str:
    """显式 `-t` 优先；否则按地址推断远程（http/sse）或本地进程（stdio）。"""
    if transport is None:
        return "http" if target.startswith(_REMOTE_PREFIXES) else "stdio"
    kind = transport.strip().lower()
    if kind not in TRANSPORTS:
        _fail(f"不支持的连接方式 {transport!r}；可选：{' / '.join(TRANSPORTS)}。")
    return kind


def _build_server(
    name: str,
    kind: str,
    target: str,
    args: list[str],
    env: dict[str, str],
    headers: dict[str, str],
    cwd: str | None,
) -> dict[str, Any]:
    """按连接方式组装 fastmcp 认识的服务配置；不适用的选项直接报错。"""
    if kind == "stdio":
        if target.startswith(_REMOTE_PREFIXES):
            _fail(f"服务 {name} 的地址看起来是远程服务；改用 `-t http` 或 `-t sse`。")
        if headers:
            _fail("`-H/--header` 只用于远程服务（-t http / sse）。")
        server: dict[str, Any] = {"command": target}
        if args:
            server["args"] = args
        if env:
            server["env"] = env
        if cwd:
            server["cwd"] = cwd
        return server

    if args:
        _fail("远程服务不接受命令参数；多余的位置参数请加 `--` 或以 `-t stdio` 显式声明。")
    if env:
        _fail("`-e/--env` 只用于本地进程（-t stdio）。")
    if cwd:
        _fail("`--cwd` 只用于本地进程（-t stdio）。")
    server = {"url": target}
    if headers:
        server["headers"] = headers
    # 只显式写 sse；http 交给 fastmcp 按地址推断。
    if kind == "sse":
        server["transport"] = "sse"
    return server


def _parse_kv(items: list[str], flag: str) -> dict[str, str]:
    """把重复的 `键=值` / `键: 值` 选项收成字典；缺分隔符或空键直接报错。

    按最先出现的分隔符切分，所以 `Authorization: Bearer a=b` 的键是 Authorization，
    而 `URL=http://x` 的键是 URL——值里另一种分隔符不会被误当成分隔符。
    """
    pairs: dict[str, str] = {}
    for item in items:
        cuts = [pos for pos in (item.find("="), item.find(":")) if pos > 0]
        if not cuts:
            _fail(f"{flag} 需要 `键=值` 或 `键: 值` 形式，收到：{item}")
        cut = min(cuts)
        key = item[:cut].strip()
        if not key:
            _fail(f"{flag} 的键不能为空，收到：{item}")
        pairs[key] = item[cut + 1 :].strip()
    return pairs


def _load_user() -> GacaConfig:
    """读用户级配置；文件损坏时明确报错，不静默覆盖用户已有的密钥。"""
    try:
        return load_scope_config("user")
    except ConfigError as exc:
        _fail(f"{exc}\n请先修复或删除该文件。")


def _save_user(cfg: GacaConfig) -> Path:
    try:
        return save_config(cfg, scope="user")
    except (ConfigError, OSError) as exc:
        _fail(f"写入配置失败：{exc}")


def _print_saved(path: Path) -> None:
    print_info(f"已写入：{path}")
    note = _project_override_note()
    if note:
        print_info(note)


def _project_override_note() -> str | None:
    """项目级配置也定义了 MCP 时提示「整键覆盖」，让用户知道实际生效值。"""
    path = project_config_path()
    if not path.is_file():
        return None
    try:
        project = load_scope_config("project")
    except ConfigError:
        return f"项目级 {path} 解析失败，实际生效配置可能不是用户级。"
    if project.mcp_servers is None and project.mcp_enabled is None:
        return None
    return f"项目级 {path} 也定义了 MCP 配置，会整键覆盖用户级；本项目实际生效值以项目级为准。"


def _fail(message: str) -> NoReturn:
    print_error(message)
    raise typer.Exit(code=1)
