.PHONY: check test

# What CI runs.
check:
	uv run mypy --strict src/
	uv run ruff check .
	uv run pytest

test:
	uv run pytest
