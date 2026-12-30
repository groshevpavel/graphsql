# Testing and performance

The unit suite covers planner limits, model bindings, aliases, dependency
loading, count semantics, cursor cleanup, cache isolation and real Strawberry
execution. A separate PostgreSQL 16 suite checks queries against the database
and inspects plans from `EXPLAIN (ANALYZE, BUFFERS)`.

## Reproduce the measurements

```bash
uv sync --locked --python 3.12
uv run --no-sync pytest -m "not integration" -q
uv run --no-sync python scripts/benchmark.py --check --json
```

The benchmark reports median process CPU time for cold and cached planning
and for conversion of 5,000 objects. It uses `tracemalloc` for peak Python
allocation during conversion. It excludes database latency and network time.
Treat absolute values as local regression signals.

## Inspect query counts

Run `python examples/quickstart.py` after installation or
`uv run --no-sync python examples/capture.py` from a checkout.
The second command regenerates the eight [interactive examples](index.md#try-it).
CI compares the generated file with the committed traces. Changing an
ORM version can change SQL aliases without changing query semantics.

Read [the contributor guide](contribute.md) before running tests against a
database. Use a disposable instance.
