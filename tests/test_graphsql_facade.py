from __future__ import annotations

import logging

from collections.abc import AsyncIterator
from dataclasses import dataclass, replace
from types import SimpleNamespace
from typing import Any, cast

import pytest
import strawberry

from sqlalchemy import Integer, String, literal
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from strawberry.types import Info

from graphsql import (
    GraphQLMappingError,
    GraphSQL,
    QueryLimitError,
    TypeRegistry,
    auto_resolve,
)


class Base(DeclarativeBase):
    """
    Base class for the SQLAlchemy test models.
    """

    pass


class FacadeModel(Base):
    """
    A model for testing immutable query operations.
    """

    __tablename__ = "test_graphsql_facade"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(length=32))


facade_registry = TypeRegistry()


@auto_resolve(
    sqlalchemy_model=FacadeModel,
    type_registry=facade_registry,
)
@strawberry.type
class FacadeType:
    """
    A projection that includes a computed flag.
    """

    id: int
    name: str

    @strawberry.field
    def projected_flag(self) -> bool | None:
        """
        Read the flag supplied by an extra SQL projection.
        """

        return getattr(self, "_projected_flag", None)


@dataclass
class FieldNode:
    """
    One field in a test selection tree.
    """

    name: str
    selections: list[FieldNode]


def _info(
    *fields: FieldNode,
    limit: int | None = None,
    offset: int | None = None,
) -> Info:
    """
    Build a resolver context for the selected fields.
    """

    return cast(
        Info,
        SimpleNamespace(
            selected_fields=[
                FieldNode(
                    name="root",
                    selections=list(fields),
                )
            ],
            context=SimpleNamespace(
                limit=limit,
                offset=offset,
            ),
        ),
    )


def _facade(*fields: FieldNode) -> GraphSQL:
    """
    Build a query for the requested fields.
    """

    return GraphSQL.from_info(
        info=_info(*fields),
        root_type=FacadeType,
        type_registry=facade_registry,
    )


def _empty_order(
    _model: type[FacadeModel],
    _order: object,
) -> list[Any]:
    """
    Return no ordering expressions.
    """

    return []


def _filter_name(
    model: type[FacadeModel],
    _filter: object,
) -> Any:
    """
    Restrict the query to rows with the expected name.
    """

    return model.name == "x"


def _by_name(
    model: type[FacadeModel],
    _order: object,
) -> list[Any]:
    """
    Sort results by name.
    """

    return [model.name.asc()]


def test_facade_filter_order_and_pagination_helpers_are_immutable() -> None:
    """
    Check that filters, sorting and pagination leave the original query intact.
    """

    original = _facade(
        FieldNode(
            name="id",
            selections=[],
        )
    )

    assert (
        original.apply_filter(
            filter_obj=None,
            build_where_fn=object(),
        )
        is original
    )
    assert (
        original.apply_filter(
            filter_obj=strawberry.UNSET,
            build_where_fn=object(),
        )
        is original
    )
    assert (
        original.apply_order(
            order_obj=None,
            build_order_fn=object(),
        )
        is original
    )
    assert (
        original.apply_order(
            order_obj=True,
            build_order_fn=_empty_order,
        )
        is original
    )
    assert original.apply_where(where_clause=None) is original
    assert original.apply_where(where_clause=True) is original
    assert original.apply_pagination() is original

    filtered = original.apply_filter(
        filter_obj="x",
        build_where_fn=_filter_name,
    )
    ordered = filtered.apply_order(
        order_obj="asc",
        build_order_fn=_by_name,
    )
    paginated = ordered.apply_pagination(
        info=_info(
            limit=7,
            offset=2,
        )
    )

    assert original.spec.predicates == ()
    assert len(paginated.spec.predicates) == 1
    assert len(paginated.spec.ordering) == 1
    assert paginated.spec.limit == 7
    assert paginated.spec.offset == 2


def test_facade_rejects_invalid_pagination_and_plan_root() -> None:
    """
    Reject invalid page parameters and mismatched plan roots.
    """

    facade = _facade(
        FieldNode(
            name="id",
            selections=[],
        )
    )

    with pytest.raises(ValueError, match="limit"):
        facade.apply_pagination(limit=-1)
    with pytest.raises(ValueError, match="offset"):
        facade.apply_pagination(offset=-1)
    with pytest.raises(QueryLimitError, match="max_page_size"):
        facade.apply_pagination(limit=facade.limits.max_page_size + 1)
    with pytest.raises(GraphQLMappingError, match="does not match"):
        GraphSQL(str, facade.plan, type_registry=facade_registry)


def test_facade_projection_join_and_diagnostics_helpers(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """
    Check extra projections, explicit joins and diagnostic SQL.
    """

    original = _facade(
        FieldNode(
            name="id",
            selections=[],
        ),
        FieldNode(
            name="projected_flag",
            selections=[],
        ),
    )

    assert original.add_column(expression=None) is original
    with pytest.raises(GraphQLMappingError, match="requires a SQL expression"):
        original.add_extra_field(
            field_name="projected_flag",
            expression=None,
        )

    configured = original.add_column(
        expression=literal(1),
        label="one",
    )
    configured = configured.add_columns(literal(2), literal(3))
    configured = configured.add_extra_field(
        field_name="projected_flag",
        expression=literal(True),
    )
    with pytest.raises(ValueError, match="non-empty relationship"):
        configured.require_filter_join()

    with caplog.at_level(logging.INFO, logger="graphsql.graphsql"):
        configured.statement(log_sql=True)
        configured.count_statement(log_sql=True)

    assert "SQL for FacadeModel" in caplog.text
    assert "count SQL for FacadeModel" in caplog.text
    assert ":param_" in configured.diagnostic_sql()
    assert "true" in configured.diagnostic_sql(literal_binds=True).lower()
    assert "count(" in configured.diagnostic_sql(count=True).lower()


def test_facade_validate_reports_missing_fields(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """
    Report unmapped fields during query validation.
    """

    facade = _facade(
        FieldNode(
            name="unknown",
            selections=[],
        )
    )

    with pytest.raises(GraphQLMappingError, match="Unmapped fields"):
        facade.validate()
    with caplog.at_level(logging.WARNING, logger="graphsql.graphsql"):
        assert facade.validate(raise_on_missing=False) is facade

    assert "Missing fields ignored" in caplog.text


async def test_projected_stream_closes_synchronous_cursor() -> None:
    """
    Close a synchronous cursor after streaming projected values.
    """

    facade = _facade(
        FieldNode(
            name="id",
            selections=[],
        ),
        FieldNode(
            name="projected_flag",
            selections=[],
        ),
    )
    facade = facade.add_extra_field(
        field_name="projected_flag",
        expression=literal(True),
    )
    model = FacadeModel(
        id=1,
        name="one",
    )

    class Row:
        """
        A result row containing an object and its projected values.
        """

        def __init__(self) -> None:
            """
            Initialize the test object's state.
            """

            self._mapping = {"__graphsql_extra__projected_flag": True}

        def __getitem__(
            self,
            index: int,
        ) -> FacadeModel:
            """
            Return the value at the requested index.
            """

            if index != 0:
                raise IndexError(index)
            return model

    class StreamResult:
        """
        A test result with a synchronous close method.
        """

        closed = False

        async def partitions(
            self,
            size: int,
        ) -> AsyncIterator[list[Row]]:
            """
            Yield the result in batches of the requested size.
            """

            assert size == 2
            yield [Row()]

        def close(self) -> None:
            """
            Record that the cursor was closed.
            """

            self.closed = True

    stream_result = StreamResult()

    class Session:
        """
        A session that returns a test cursor for streaming.
        """

        async def stream(
            self,
            _statement: Any,
        ) -> StreamResult:
            """
            Return the test result stream.
            """

            return stream_result

    result = [
        item
        async for item in facade.stream(Session(), partition_size=2)
    ]  # fmt: skip

    assert result[0].projected_flag is True
    assert stream_result.closed is True


async def test_stream_rejects_invalid_session_and_partition_size() -> None:
    """
    Reject sessions without streaming support and invalid partition sizes.
    """

    facade = _facade(
        FieldNode(
            name="id",
            selections=[],
        )
    )

    with pytest.raises(ValueError, match="greater than 0"):
        await anext(facade.stream(object(), partition_size=0))
    with pytest.raises(GraphQLMappingError, match="does not support"):
        await anext(facade.stream(object()))


def test_facade_detects_missing_compiled_mapper_defensively() -> None:
    """
    Report a missing compiled mapper when accessing the query.
    """

    facade = _facade(
        FieldNode(
            name="id",
            selections=[],
        )
    )
    without_mapper = replace(facade, _result_mapper=None)
    object.__setattr__(without_mapper, "_result_mapper", None)

    with pytest.raises(GraphQLMappingError, match="was not initialized"):
        _ = without_mapper.result_mapper
