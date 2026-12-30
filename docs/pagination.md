# Pagination and counts

Start with a shared filter. The count query includes that filter and omits
response-only projections, ordering and page limits.

```python
graph = GraphSQL.from_info(info, Publication, type_registry=registry)
graph = graph.apply_where(Book.pages > 100)
graph = graph.transform_result(lambda stmt: stmt.order_by(Book.id))
graph = graph.apply_pagination(limit=20, offset=0)

items = await graph.fetch_all(session)
total = await session.scalar(graph.count_statement())
```

Choose a deterministic ordering with a unique tie breaker. A page and its
count are separate statements. Choose your transaction isolation according
to the consistency you need.

## Filter collections

For an author with a `books` collection, use
`Author.books.any(Book.pages > 100)` as the predicate. SQLAlchemy
expresses the test as `EXISTS` without multiplying root rows.

Use `require_filter_join("author")` for a predicate that needs a to-one
join. It participates in both statements. Ambiguous paths and to-many
filter joins are rejected by the result compiler.

## Page wrappers

If your result contains `items` and `total`, pass the item type to
`from_info`. For a different wrapper name pass `pagination_field="records"`.
Wrapper-only fields can appear in diagnostics. Validate selection paths at
the correct level and avoid loading items for a count-only operation.

Use `apply_where` for tenant and permission predicates. A result-only
transform cannot constrain the separate count.
