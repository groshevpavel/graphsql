# GraphSQL

Turn a Strawberry GraphQL selection into a SQLAlchemy 2 query. GraphSQL
selects columns, batches relationship loads and maps rows back to Strawberry
objects. Your application controls access, transactions and ordering.

[Documentation](https://groshevpavel.github.io/graphsql/) ·
[Runnable example](https://github.com/groshevpavel/graphsql/blob/v0.1.1rc1/examples/quickstart.py) ·
[Changelog](https://github.com/groshevpavel/graphsql/blob/v0.1.1rc1/CHANGELOG.md)

## Install

Use Python 3.12 or later.

```bash
python -m pip install graphsql
```

## Try it

Run the [complete script](https://groshevpavel.github.io/graphsql/quickstart/)
from the repository root with the SQLite driver installed.

```bash
python -m pip install graphsql aiosqlite
python examples/quickstart.py
```

The example uses a temporary in-memory database with two books by the same
author. No credentials or external database are required.

```graphql
{
  books {
    id
    title
    author { fullName }
    readingHours
  }
}
```

In this example, the root query reads `id`, `title` and `pages`. The
`readingHours` resolver needs the page count. A second query loads authors
for the whole page. Remove `author` and the second query disappears.
[Change the selection and inspect the SQL](https://groshevpavel.github.io/graphsql/#try-it).

## How it fits

Declare the mapping once. The order of decorators matters.

```python
@auto_resolve(Book, type_registry=registry)
@strawberry.type
class Publication:
    id: int
    title: str
    author: Annotated[Writer, join(relationship_attr="author")]
    _pages: strawberry.Private[int] = 0

    @strawberry.field
    @depends_on("pages")
    def reading_hours(self) -> int:
        return (self._pages + 29) // 30
```

Inside a Strawberry resolver, pass the active `Info` and return type.
Each operation returns a new query object.

```python
graph = GraphSQL.from_info(info, Publication, type_registry=registry)
graph = graph.validate().apply_where(Book.id > 0)
graph = graph.transform_result(lambda stmt: stmt.order_by(Book.id))
graph = graph.apply_pagination(limit=20)
items = await graph.fetch_all(session)
total = await session.scalar(graph.count_statement())
```

Use `apply_where` for access predicates shared by data and count.
GraphSQL does not enforce permissions or handle mutations. The default
limit is 1,000 root rows. Collections can contain more rows than their
parents. Choose a separate pagination strategy for very large collections.

## Compatibility

Python 3.12–3.14 are tested. SQLAlchemy with asyncio support and Strawberry
are installed as dependencies. Supply your own database driver.
The test suite covers SQLite and PostgreSQL 16.

[Contributing](https://github.com/groshevpavel/graphsql/blob/v0.1.1rc1/CONTRIBUTING.md) · [Security](https://github.com/groshevpavel/graphsql/blob/v0.1.1rc1/SECURITY.md) · [MIT](https://github.com/groshevpavel/graphsql/blob/v0.1.1rc1/LICENSE)
