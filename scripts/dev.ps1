# 本地开发辅助：同步依赖并运行测试/检查。
# 用法：pwsh -File scripts/dev.ps1
$ErrorActionPreference = 'Stop'

uv sync
uv run ruff check src tests
uv run pytest -q
