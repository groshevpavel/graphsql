# Limits and caching

| Budget | Default |
| --- | ---: |
| Depth | 10 |
| Selection nodes | 500 |
| Relationship paths | 50 |
| Projected fields and dependencies | 250 |
| Root page size | 1,000 |

```python
limits = QueryLimits(max_depth=6, max_nodes=200, max_page_size=100)
graph = GraphSQL.from_info(
    info, Publication, type_registry=registry, limits=limits,
)
```

Depth and node checks run before cache lookup. The remaining selection
budgets use the compiled paths. A limit bounds a single plan. It does
not measure row counts inside a collection, the cost of custom SQL or
work performed by remote resolvers. Configure request-level timeouts
and GraphQL validation in the host application.

## Cache lifetime

A process-local LRU stores up to 1,000 plans per default registry cache.
Keys separate schemas, root types, registry revisions, limits and pagination
wrappers. Aliases, arguments and directive values affect the selection
fingerprint. The cache stores plans only. Each resolver builds its own
predicates, ordering and session-specific statement.

For an isolated planner, instantiate
`SelectionPlanner(registry, cache_size=128)` and inspect
`planner.cache.stats()`. Pass `use_cache=False` to `plan` for a cold run.
