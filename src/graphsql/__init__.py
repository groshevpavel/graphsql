"""Public API for the path-aware GraphSQL query compiler."""

from __future__ import annotations

from .analyzers import SelectionPlanner
from .builders import SQLCompiler
from .converters import CompiledResultMapper
from .decorators import auto_resolve, depends_on, depends_on_parent
from .exceptions import (
    ConfigurationError,
    ConversionError,
    GraphQLMappingError,
    GraphSQLError,
    QueryLimitError,
    RecursionDepthError,
    ValidationError,
)
from .graphsql import GraphSQL
from .markers import column, join
from .registry import TypeRegistry
from .types import FilterJoinSpec, QueryLimits, QueryPlan, QuerySpec
from .validation import validate_schema


__version__ = "0.1.0rc1"
__all__ = [
    "GraphSQL",
    "TypeRegistry",
    "QueryLimits",
    "QueryPlan",
    "QuerySpec",
    "FilterJoinSpec",
    "SelectionPlanner",
    "SQLCompiler",
    "CompiledResultMapper",
    "auto_resolve",
    "column",
    "join",
    "depends_on",
    "depends_on_parent",
    "validate_schema",
    "GraphSQLError",
    "GraphQLMappingError",
    "RecursionDepthError",
    "QueryLimitError",
    "ConfigurationError",
    "ValidationError",
    "ConversionError",
]
