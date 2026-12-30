from __future__ import annotations

import time

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Annotated, Any

import pytest
import strawberry

from sqlalchemy import Integer, String, select
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from graphsql import (
    CompiledResultMapper,
    GraphQLMappingError,
    QueryPlan,
    SelectionPlanner,
    TypeRegistry,
    auto_resolve,
    column,
)
from graphsql.converters import _get_loaded_attributes
from graphsql.graphsql import _render_sql


class Base(DeclarativeBase):
    """
    Base class for the SQLAlchemy test models.
    """

    pass


class NFRecord(Base):
    """
    A model for testing planner and mapper performance.
    """

    __tablename__ = "test_nf_record"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str | None] = mapped_column(String(length=64))
    code: Mapped[str | None] = mapped_column(String(length=32))
    score: Mapped[int | None] = mapped_column(Integer)


nf_registry = TypeRegistry()


@auto_resolve(
    sqlalchemy_model=NFRecord,
    type_registry=nf_registry,
)
@strawberry.type
class NFRecordType:
    """
    The projection used in performance tests.
    """

    id: int
    name: str | None
    code: str | None = None
    score: Annotated[int | None, column(name="score")] = None


@dataclass
class FieldNode:
    """
    One field in a test selection tree.
    """

    name: str
    selections: list[FieldNode]


def _info(*fields: FieldNode) -> SimpleNamespace:
    """
    Build a resolver context for the selected fields.
    """

    return SimpleNamespace(
        selected_fields=[
            FieldNode(
                name="root",
                selections=list(fields),
            )
        ]
    )


def _plan() -> QueryPlan:
    """
    Build a selection plan for the benchmark fixture.
    """

    return SelectionPlanner(type_registry=nf_registry).plan(
        info=_info(
            FieldNode(
                name="id",
                selections=[],
            ),
            FieldNode(
                name="name",
                selections=[],
            ),
            FieldNode(
                name="score",
                selections=[],
            ),
        ),
        root_type=NFRecordType,
    )


def test_plan_cache_hit_is_faster_than_cold_path() -> None:
    """
    Compare the cost of a cache hit with the cost of building a fresh plan.
    """

    info = _info(
        FieldNode(
            name="id",
            selections=[],
        ),
        FieldNode(
            name="name",
            selections=[],
        ),
        FieldNode(
            name="score",
            selections=[],
        ),
    )
    planner = SelectionPlanner(type_registry=nf_registry)

    cold_iters = 400
    started = time.perf_counter()
    for _ in range(cold_iters):
        planner.plan(
            info=info,
            root_type=NFRecordType,
            use_cache=False,
        )
    cold_elapsed = time.perf_counter() - started

    planner.cache.clear()
    planner.plan(
        info=info,
        root_type=NFRecordType,
    )
    hot_iters = 4000
    started = time.perf_counter()
    for _ in range(hot_iters):
        planner.plan(
            info=info,
            root_type=NFRecordType,
        )
    hot_elapsed = time.perf_counter() - started

    assert hot_elapsed / hot_iters < cold_elapsed / cold_iters
    assert planner.cache.stats().hits >= hot_iters


def test_cache_eviction_keeps_bounded_size_under_load() -> None:
    """
    Keep the plan cache within its capacity under load.
    """

    planner = SelectionPlanner(
        type_registry=nf_registry,
        cache_size=20,
    )
    for index in range(70):
        planner.plan(
            info=_info(
                FieldNode(
                    name=f"unknown_{index}",
                    selections=[],
                )
            ),
            root_type=NFRecordType,
        )

    stats = planner.cache.stats()
    assert stats.size == 20
    assert stats.evictions == 50


def test_concurrent_plan_cache_access_is_stable() -> None:
    """
    Check that concurrent lookups return consistent plans.
    """

    info = _info(
        FieldNode(
            name="id",
            selections=[],
        ),
        FieldNode(
            name="name",
            selections=[],
        ),
    )
    planner = SelectionPlanner(type_registry=nf_registry)

    def worker(_index: int) -> QueryPlan:
        """
        Request a plan from a worker thread.
        """

        return planner.plan(
            info=info,
            root_type=NFRecordType,
        )

    with ThreadPoolExecutor(max_workers=12) as pool:
        results = list(pool.map(worker, range(300)))

    assert results
    assert all(
        result is results[0]
        for result in results
    )  # fmt: skip


def test_compiled_mapper_handles_large_batch_without_degradation() -> None:
    """
    Check conversion costs for a large batch of ORM objects.
    """

    items = [
        NFRecord(
            id=index,
            name=f"user-{index}",
            score=index,
        )
        for index in range(3000)
    ]
    mapper = CompiledResultMapper(
        plan=_plan(),
        registry=nf_registry,
    )

    started = time.perf_counter()
    converted = mapper.map_many(orm_objects=items)
    elapsed = time.perf_counter() - started

    assert len(converted) == 3000
    assert elapsed < 5.0


def test_diagnostic_sql_uses_placeholders_by_default() -> None:
    """
    Preserve parameter placeholders in diagnostic SQL by default.
    """

    statement = select(NFRecord).where(NFRecord.id == 7)

    sql = _render_sql(statement=statement)
    literal_sql = _render_sql(
        statement=statement,
        literal_binds=True,
    )

    assert ":id_1" in sql
    assert "= 7" in literal_sql


def test_diagnostic_sql_reports_compile_failure() -> None:
    """
    Report a compilation failure when rendering diagnostic SQL.
    """

    class BrokenStatement:
        """
        A statement that always fails to compile.
        """

        def compile(
            self,
            *_args: Any,
            **_kwargs: Any,
        ) -> Any:
            """
            Simulate an SQL compilation failure.
            """

            raise RuntimeError("always broken")

    with pytest.raises(
        GraphQLMappingError, match="Could not compile SQL diagnostic"
    ):
        _render_sql(statement=BrokenStatement())  # type: ignore[arg-type]


def test_loaded_attrs_returns_empty_on_inspection_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Return an empty attribute mapping if ORM inspection fails.
    """

    monkeypatch.setattr(
        "graphsql.converters.sa_inspect",
        lambda _obj: (
            _
            for _ in ()
        ).throw(RuntimeError("inspect failed")),
    )  # fmt: skip

    assert (
        _get_loaded_attributes(
            orm_obj=NFRecord(
                id=1,
                name="x",
                score=1,
            )
        )
        == {}
    )


@pytest.mark.parametrize("field_name", ["name", "code"])
def test_nullable_business_field_with_error_like_name_is_planned(
    field_name: str,
) -> None:
    """
    Plan nullable fields even when their names resemble error metadata.
    """

    plan = SelectionPlanner(type_registry=nf_registry).plan(
        info=_info(
            FieldNode(
                name=field_name,
                selections=[],
            )
        ),
        root_type=NFRecordType,
        use_cache=False,
    )

    assert [
        field.name
        for field in plan.root.scalar_fields
    ] == [field_name]  # fmt: skip
