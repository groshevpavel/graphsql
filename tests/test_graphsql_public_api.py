from __future__ import annotations

import importlib.util

from dataclasses import FrozenInstanceError
from importlib.metadata import version
from pathlib import Path

import pytest

import graphsql
import graphsql.types
import graphsql.builders
import graphsql.analyzers
import graphsql.converters


def test_public_api_contains_only_stable_and_advanced_contracts() -> None:
    """
    Check the documented public exports.
    """

    assert set(graphsql.__all__) == {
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
    }


@pytest.mark.parametrize(
    "module_name", ["graphsql.mutations", "graphsql.resolvers"]
)
def test_removed_modules_are_not_packaged(module_name: str) -> None:
    """
    Keep removed modules out of the installed package.
    """

    assert importlib.util.find_spec(module_name) is None


@pytest.mark.parametrize(
    "name",
    [
        "GraphQLAnalyzer",
        "SQLQueryBuilder",
        "QueryStructure",
        "convert_to_strawberry",
        "MutationBuilder",
        "set_log_level",
        "get_logger",
        "BoundedLRU",
        "FieldMetadata",
        "flatten_label",
    ],
)
def test_removed_names_are_not_top_level_exports(name: str) -> None:
    """
    Keep retired names out of the top-level namespace.
    """

    assert not hasattr(graphsql, name)


def test_removed_flat_pipeline_is_absent_from_internal_modules() -> None:
    """
    Check that internal modules no longer expose the old flat query pipeline.
    """

    assert not hasattr(graphsql.analyzers, "GraphQLAnalyzer")
    assert not hasattr(graphsql.analyzers, "analyze_query")
    assert not hasattr(graphsql.builders, "SQLQueryBuilder")
    assert not hasattr(graphsql.converters, "convert_to_strawberry")
    assert not hasattr(graphsql.types, "QueryStructure")


def test_graphsql_facade_is_immutable() -> None:
    """
    Verify that the query object is immutable.
    """

    dataclass_params = vars(graphsql.GraphSQL)["__dataclass_params__"]
    assert dataclass_params.frozen is True
    facade = object.__new__(graphsql.GraphSQL)
    with pytest.raises(FrozenInstanceError):
        facade.root_model = object  # type: ignore[misc]


def test_package_ships_typing_marker() -> None:
    """
    Include the py.typed marker in the installed distribution.
    """

    assert importlib.util.find_spec("graphsql") is not None
    package_path = graphsql.__path__[0]
    assert (Path(package_path) / "py.typed").is_file()


def test_runtime_version_matches_package_metadata() -> None:
    """
    Match the runtime version to the installed package metadata.
    """

    assert graphsql.__version__ == version("graphsql")
