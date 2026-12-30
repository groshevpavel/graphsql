# Installation

GraphSQL targets Python 3.12 and later. CI covers Python 3.12, 3.13 and 3.14.

## Run the candidate

From a checkout, use an isolated virtual environment.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install . aiosqlite
python examples/quickstart.py
```

On Windows use `.venv\Scripts\Activate.ps1` in PowerShell.
The SQLite database exists only while the process runs.

## Dependencies

| Package | Supported range | Purpose |
| --- | --- | --- |
| Strawberry GraphQL | `>=0.343.3,<1` | GraphQL schema and resolver information |
| SQLAlchemy | `>=2.0.38,<3` with `asyncio` | Statements, ORM loading and sessions |
| Database driver | Chosen by the application | Use `aiosqlite` for the demo or `psycopg[binary]` for PostgreSQL |

Use a dedicated environment for your application. If a dependency resolver
reports a conflict, inspect `python -m pip check` before changing versions.

Continue with the [complete quick start](quickstart.md).
