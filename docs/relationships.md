# Relationships

A nested object uses a registered target type. A collection uses a list of
that type. GraphSQL checks the cardinality against SQLAlchemy when compiling
the registry.

```python
author: Annotated[Writer, join(relationship_attr="author")]
```

For the catalog example, `books { title author { fullName } }` loads
the page first, then uses SQLAlchemy's `selectinload` to fetch authors.
Two books use two SQL statements in the [recorded run](index.md#try-it).
The number of statements can grow with nested paths and batch sizes.

## Project a scalar

If the response needs one value from a to-one relationship, add this field
to the Strawberry type.

```python
author_name: Annotated[
    str | None,
    join(relationship_attr="author", flatten="full_name"),
] = None
```

At the root, GraphSQL adds an aliased outer join and a labeled expression.
A missing author can yield `None`. Nested scalar projections use a loader
for their exact path. Flattening a collection would change the number of
root rows and fails validation.

## Multiple views

Two fields may target the same ORM class through different relationships.
Specify each `relationship_attr` and annotate the correct Strawberry type.
Aliases of one relationship share the loaded columns required by both
selections. Use [EXISTS filtering](pagination.md) for collection predicates.
