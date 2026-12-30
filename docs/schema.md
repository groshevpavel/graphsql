# Schema API

## Registration

| Symbol | Purpose |
| --- | --- |
| `TypeRegistry()` | Hold independent type and model bindings for a schema |
| `auto_resolve(sqlalchemy_model, *, strict=True, type_registry=None)` | Register a Strawberry class and its resolver dependencies |
| `validate_schema(raise_on_error=True, strict=True, verbose=True, type_registry=None)` | Check mappings, then freeze the registry on success |
| `column(name=None)` | Bind an annotated field to a column |
| `join(table_name=None, relationship_attr=None, *, secondary=None, is_list=None, flatten=None)` | Describe a relationship or to-one scalar projection |
| `depends_on(*columns)` | Supply hidden local or dotted columns to a resolver |
| `depends_on_parent(*columns, model=None, alias=None)` | Supply columns of the nearest selected ancestor of the specified model |

## Registry lifecycle

Call `register(strawberry_type, sqlalchemy_model, manual_fields=...)` for
explicit low-level registration, or use the decorator to collect method
dependencies. Direct registration requires you to provide manual field
metadata. Use `get_fields` to inspect it.

`compile()` validates the bindings and resolves relationship targets.
`freeze()` compiles and locks the registry. `get_binding(type)` retrieves
a binding. A different Strawberry type may map to the same ORM class.

See [mapping](mapping.md), [relationships](relationships.md) and
[resolver dependencies](dependencies.md) for complete scenarios.
