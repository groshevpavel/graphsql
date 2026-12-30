# Planning and mapping

A resolver typically needs only `GraphSQL.from_info`. Use the components
below for custom execution, instrumentation or debugging.

1. `TypeRegistry` binds each Strawberry field to its model or resolver.
2. `SelectionPlanner` reads aliases, fragments, directives and paths.
3. `QueryPlan` records the selection tree, cost and diagnostics.
4. `QuerySpec` supplies filters, ordering, limits and extra projections.
5. `SQLCompiler` builds separate SQLAlchemy statements for results and counts.
6. `CompiledResultMapper` walks loaded values along selected paths and
   builds the corresponding Strawberry objects.

```python
from graphsql import (
    CompiledResultMapper,
    QuerySpec,
    SQLCompiler,
    SelectionPlanner,
)

planner = SelectionPlanner(registry)
plan = planner.plan(info, Publication)
spec = QuerySpec(predicates=(Book.pages > 100,), limit=20)
statement = SQLCompiler().compile_result(plan, spec)
result = await session.execute(statement)
items = CompiledResultMapper(plan, registry).map_result(result)
```

Use `FilterJoinSpec(path=("author",))` inside `QuerySpec.filter_joins`
for explicit to-one filter joins. Low-level callers must set their own
limit and check `plan.diagnostics`. The facade applies the default page
limit and exposes `validate()`.

## Why keep two paths?

The selection `writer: author { fullName }` has the schema path
`author.fullName` and the response path `writer.fullName`. The ORM uses
the relationship `author` and attribute `full_name`. This separation lets
multiple response aliases share a load while Strawberry formats the result.
