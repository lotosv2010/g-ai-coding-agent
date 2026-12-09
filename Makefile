.PHONY: sync test lint fmt sandbox-setup clean

sync:
	uv sync

test:
	uv run pytest -q

lint:
	uv run ruff check src tests

fmt:
	uv run ruff format src tests

sandbox-setup:
	pwsh -File scripts/setup-sandbox.ps1

clean:
	rm -rf .pytest_cache .ruff_cache .mypy_cache
