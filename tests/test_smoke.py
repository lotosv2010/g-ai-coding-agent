"""冒烟测试：保证包可导入、CLI 入口可加载。"""

from g_ai_coding_agent.cli.main import app


def test_cli_app_importable() -> None:
    assert app.info.name == "gai"
