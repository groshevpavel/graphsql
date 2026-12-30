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
    Основа тестовых моделей SQLAlchemy.
    """

    pass


class NFRecord(Base):
    """
    Модель NFRecord для проверки выборки.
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
    Проекция NFRecordType для проверки выборки.
    """

    id: int
    name: str | None
    code: str | None = None
    score: Annotated[int | None, column(name="score")] = None


@dataclass
class FieldNode:
    """
    Поле тестового дерева выбора.
    """

    name: str
    selections: list[FieldNode]


def _info(*fields: FieldNode) -> SimpleNamespace:
    """
    Собрать контекст выбора полей.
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
    Построить план для контрольной выборки.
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
    Проверить выигрыш при повторном обращении к кешу.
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
    Проверить ограничение размера кеша под нагрузкой.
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
    Проверить параллельное чтение кеша планов.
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
        Запросить план в рабочем потоке.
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
    Проверить преобразование большого пакета записей.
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
    Проверить сохранение параметров в диагностическом SQL.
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
    Проверить обработку ошибки компиляции SQL.
    """

    class BrokenStatement:
        """
        Тестовый объект BrokenStatement для проверки выборки.
        """

        def compile(
            self,
            *_args: Any,
            **_kwargs: Any,
        ) -> Any:
            """
            Воспроизвести ошибку компиляции SQL.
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
    Проверить резервное поведение при ошибке инспекции.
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
    Проверить выбор полей с именами, похожими на поля ошибок.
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
