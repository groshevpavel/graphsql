# Quick start

After [installation](installation.md), run the file below. One author wrote
two books. Selecting the author's name produces a second query shared by
both books.

```bash
python examples/quickstart.py
```

## What to look for

1. `@strawberry.type` builds the type before `@auto_resolve` registers it.
2. `validate_schema` checks and freezes the registry once.
3. `GraphSQL.from_info` reads the selection inside the resolver.
4. `fetch_all` loads data and maps the results before the session closes.

## Complete script

```python
--8<-- "examples/quickstart.py"
```

## Change the selection

Replace `QUERY` with `"{ books { title readingHours } }"`. The response
contains 4 and 7 hours. The SQL selects `pages` for the calculation and
omits the author relationship. With just `title`, the query reads the
primary key and title. Try all eight cases in the [explorer](index.md#try-it).

The query records SQL using an engine event for teaching. Applications
should avoid recording sensitive parameter values.
