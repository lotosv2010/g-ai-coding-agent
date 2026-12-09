"""CLI 入口占位。

后续在此按阶段注册子命令（chat / run / deploy / mcp ...）。
"""

import typer

app = typer.Typer(
    name="gai",
    help="AI 编程智能体：本地编码 + 沙盒运行 + 持续部署",
    no_args_is_help=True,
)


@app.callback()
def main() -> None:
    """AI 编程智能体：本地编码 + 沙盒运行 + 持续部署。"""


@app.command()
def version() -> None:
    """打印版本号。"""
    from importlib.metadata import version as pkg_version

    print(pkg_version("g-ai-coding-agent"))
