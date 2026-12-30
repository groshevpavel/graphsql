# Errors and diagnostics

Catch `GraphSQLError` as the common base at the application boundary.
Map errors to safe client messages. Raw exceptions can include internal
model, field and table names.

| Exception | What to check |
| --- | --- |
| `ConfigurationError` | Model registration, target type, cardinality, missing dependency or frozen registry |
| `GraphQLMappingError` | Unmapped selection, conflicting alias, filter join or statement compilation |
| `QueryLimitError` | Inspect `limit_name`, `actual` and `limit` |
| `RecursionDepthError` | Reduce selection depth or review the configured limit |
| `ValidationError` | Reported validation details when raised explicitly |
| `ConversionError` | Missing projection label, unexpected row shape or missing parent |

## A selected value is missing

1. Call `graph.validate()` and inspect `graph.plan.diagnostics`.
2. Check the Strawberry name, ORM attribute and `column` marker.
3. Review the resolver's `depends_on` declaration.
4. Call `graph.diagnostic_sql()` for the root query. Relationship loaders
   can issue additional statements. Use SQLAlchemy events to see them.

By default, diagnostic SQL retains placeholders. Literal rendering can
expose user data. Keep SQL and parameter values out of public bug reports.
