# Mapping fields

Each registered Strawberry type describes a view of one SQLAlchemy model.
Several views can use the same model. Keep a registry per schema and pass
it explicitly during registration, validation and query planning.

```python
from typing import Annotated
import strawberry
from graphsql import TypeRegistry, auto_resolve, column, validate_schema

registry = TypeRegistry()

@auto_resolve(Book, type_registry=registry)
@strawberry.type
class BookCard:
    id: int
    display_title: Annotated[str, column("title")]

validate_schema(type_registry=registry)
```

Here `Book` is the model from the [quick start](quickstart.md).
The client can ask for `caption: displayTitle`. GraphSQL resolves the
schema name through Strawberry's configured name converter, uses
`display_title` on the Python object and reads `Book.title` in SQL.
Strawberry writes `caption` into the response.

## Schema configuration

A schema with `StrawberryConfig(auto_camel_case=False)` accepts
`display_title`. You can also use an explicit name on a Strawberry
resolver. Keep the same schema object for repeat requests so that
cached plans remain reusable.

## Startup validation

Register every projection before calling `validate_schema`. It checks
relationships, parent dependencies, cardinality and columns. A successful
check freezes the registry. Use a fresh registry to rebuild a schema.
Call `graph.validate()` inside the resolver to surface unmapped selections.
