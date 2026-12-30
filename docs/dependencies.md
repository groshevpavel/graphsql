# Resolver dependencies

Manual resolvers run in Strawberry. Declare every additional database
value they read. The planner loads dependencies only when their field
is selected.

```python
_pages: strawberry.Private[int] = 0

@strawberry.field
@depends_on("pages")
def reading_hours(self) -> int:
    return (self._pages + 29) // 30
```

GraphSQL fills `_pages` from `Book.pages`. A query for `readingHours`
can use this value without exposing the underlying page count in the schema.

## Related values

`@depends_on("author.full_name")` supplies `self._author_full_name`.
For a collection, the corresponding value is a list. A dotted dependency
describes one relationship and one column. Use mapped relationships for
deeper traversal.

## Parent values

On a child resolver, `@depends_on_parent(Book.title)` provides
`self._Book_title` from the nearest matching ancestor. The selected path
must include that ancestor. Prefer mapped attributes so mistakes surface
during schema setup.

## External data

A remote API is outside the SQL plan. Declare the local key with
`@depends_on` and use a request-scoped DataLoader in `info.context` to batch
external lookups. Keep authorization checks in the resolver or service.
