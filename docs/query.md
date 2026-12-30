# Query API

`from graphsql import GraphSQL`

## Build a request

`GraphSQL.from_info(info, root_type, pagination_field="items", *, type_registry=..., limits=...)`
creates a query for one resolver call. Pass the Strawberry projection as
`root_type`. The registry must know this type and its ORM model.

The query object is immutable. Keep the return value of each operation.

| Method | Effect |
| --- | --- |
| `apply_where(condition)` | Add a SQLAlchemy predicate to data and count |
| `apply_filter(value, build_where_fn)` | Call the builder with the root model and filter, ignoring `None` and `UNSET` |
| `apply_order(value, build_order_fn)` | Append ordering expressions from the builder |
| `apply_pagination(info=None, *, limit=None, offset=None)` | Use explicit numbers or context attributes |
| `require_filter_join(*path, is_outer=False)` | Include a relationship path in both statements |
| `add_column(expression, label=None)` | Add one unmapped expression to result SQL |
| `add_columns(*expressions)` | Add several unmapped expressions |
| `add_extra_field(field_name, expression, default=None)` | Project an expression into a registered field |
| `transform_result(fn)` | Transform the final data statement |
| `transform_count(fn)` | Transform the count subquery |
| `validate(raise_on_missing=True)` | Report unmapped selections and return the query |

## Execute or inspect

```python
items = await graph.fetch_all(session)
total = await session.scalar(graph.count_statement())
```

`statement()` and `count_statement()` return SQLAlchemy `Select` objects.
`diagnostic_sql(count=False, literal_binds=False)` returns SQL text.
`stream(session, partition_size=500)` is an async iterator. See
[streaming](streaming.md) for early closure and driver requirements.

## Advanced projections

Use `add_extra_field` when a SQL expression supplies a computed value.
Declare the target on the type and read the private backing value in its
resolver. Give each expression a distinct field name. Use `add_column`
when you intend to consume the SQLAlchemy row yourself.
