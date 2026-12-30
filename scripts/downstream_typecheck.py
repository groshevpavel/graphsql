"""Strict downstream typing smoke test for the installed GraphSQL wheel."""

from __future__ import annotations

from typing import Any, assert_type

from sqlalchemy import Select
from strawberry.types import Info

from graphsql import (
    CompiledResultMapper,
    GraphSQL,
    QueryLimits,
    QueryPlan,
    QuerySpec,
    SelectionPlanner,
    SQLCompiler,
    TypeRegistry,
)


def compile_facade(
    info: Info[Any, Any],
    root_type: type[Any],
    registry: TypeRegistry,
) -> GraphSQL:
    """
    Check the public API from the perspective of a typed client.
    """

    limits = QueryLimits(
        max_depth=5,
        max_page_size=100,
    )
    plan = SelectionPlanner(
        type_registry=registry,
        limits=limits,
    ).plan(
        info=info,
        root_type=root_type,
    )
    assert_type(plan, QueryPlan)
    facade = GraphSQL.from_info(
        info=info,
        root_type=root_type,
        type_registry=registry,
        limits=limits,
    )
    assert_type(facade.spec, QuerySpec)
    assert_type(facade.result_mapper, CompiledResultMapper)
    assert_type(facade.statement(), Select[Any])
    assert_type(facade.count_statement(), Select[Any])
    assert_type(SQLCompiler().compile_result(plan=plan), Select[Any])

    return facade
