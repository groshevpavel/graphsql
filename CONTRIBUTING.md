# Contributing to GraphSQL

Use Python 3.12 or later and uv. Start with a failing test that captures
the affected selection, SQL and response. Use a real Strawberry schema
when testing field names or directives.

```bash
uv sync --locked --group docs --python 3.12
uv run --no-sync ruff check src tests scripts examples
uv run --no-sync ruff format --check src tests scripts examples
uv run --no-sync mypy --strict src scripts tests examples
uv run --no-sync coverage run -m pytest -m "not integration" -q
uv run --no-sync coverage report
uv run --no-sync python scripts/benchmark.py --check --json
uv run --no-sync zensical build --clean --strict
uv run --no-sync python scripts/check_docs.py
```

## PostgreSQL integration

Set `GRAPHSQL_TEST_POSTGRES_URL` to a disposable database using the
`postgresql+psycopg` dialect. The suite creates and drops its own schema.
Run `uv run --no-sync pytest tests/integration -q`. Without that variable
the four integration tests are skipped.

## Pull requests

Include the failing case, expected response and query count, supported
versions, and the checks you ran. Keep examples reproducible without
external services. Use explicit imports, typed signatures, 80-column
Python files and multiline docstrings. Write all documentation and docstrings
in English, including those in examples, tests and maintenance scripts.
Update the changelog for user-visible changes.
