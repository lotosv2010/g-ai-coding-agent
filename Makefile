.PHONY: sync test lint fmt verify build run clean

sync:
	uv sync

test:
	uv run pytest -q

lint:
	uv run ruff check src tests

fmt:
	uv run ruff format src tests

# 提交前的最小检查：静态检查 + 唯一能跑的集成检查（RAG MCP 契约）。
verify:
	uv run ruff check src tests
	uv run python scripts/check_rag_mcp.py --project-root .

build:
	docker build -t gaca:dev .

run:
	docker compose run --rm gaca

clean:
	rm -rf .pytest_cache .ruff_cache .mypy_cache
