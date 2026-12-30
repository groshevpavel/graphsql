# Changelog

## 0.1.1rc1

- Use English throughout the API docstrings, examples, tests and scripts.
- Clarify how to build a query, apply filters and close a stream early.
- Document the English language convention for contributors.

## 0.1.0

First public PyPI release. The library has the same behavior as 0.1.0rc1.

- Compile Strawberry selections, fragments, aliases and conditional fields.
- Map SQLAlchemy relationships, declared dependencies and scalar projections.
- Apply selection limits, count matching rows and stream results.
- Run the SQLite quick start and compare eight recorded SQL traces in the
  [interactive guide](https://groshevpavel.github.io/graphsql/#try-it).

The 0.1 API is in beta. Access policies and session lifetimes belong to the
host application. The test matrix covers Python 3.12 through 3.14.

## 0.1.0rc1

First public release candidate. GraphSQL builds SQLAlchemy statements from Strawberry selections, maps rows to typed objects and supports asynchronous fetching and streaming.
