from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from types import SimpleNamespace

import strawberry

from sqlalchemy import Integer, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from graphsql import GraphSQL, SelectionPlanner, TypeRegistry
from graphsql.cache import PlanCache


class Base(DeclarativeBase):
    """
    Основа тестовых моделей SQLAlchemy.
    """

    pass


class ConcurrentAlpha(Base):
    """
    Модель ConcurrentAlpha для проверки изоляции.
    """

    __tablename__ = "test_graphsql_concurrent_alpha"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    alpha: Mapped[str] = mapped_column(String(length=32))


class ConcurrentBeta(Base):
    """
    Модель ConcurrentBeta для проверки изоляции.
    """

    __tablename__ = "test_graphsql_concurrent_beta"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    beta: Mapped[str] = mapped_column(String(length=32))


@strawberry.type
class ConcurrentAlphaType:
    """
    Проекция ConcurrentAlphaType для проверки изоляции.
    """

    id: int
    alpha: str


@strawberry.type
class ConcurrentBetaType:
    """
    Проекция ConcurrentBetaType для проверки изоляции.
    """

    id: int
    beta: str


@dataclass
class FieldNode:
    """
    Поле тестового дерева выбора.
    """

    name: str
    selections: list[FieldNode]


def _info(field_name: str) -> SimpleNamespace:
    """
    Собрать контекст выбора полей.
    """

    return SimpleNamespace(
        selected_fields=[
            FieldNode(
                name="root",
                selections=[
                    FieldNode(
                        name="id",
                        selections=[],
                    ),
                    FieldNode(
                        name=field_name,
                        selections=[],
                    ),
                ],
            )
        ]
    )


def test_independent_registries_compile_concurrently() -> None:
    """
    Проверить параллельную компиляцию изолированных реестров.
    """

    def compile_registry(index: int) -> tuple[type[object], tuple[str, ...]]:
        """
        Скомпилировать привязки отдельного реестра.
        """

        local_registry = TypeRegistry()
        strawberry_type, model = (
            (ConcurrentAlphaType, ConcurrentAlpha)
            if index % 2 == 0
            else (ConcurrentBetaType, ConcurrentBeta)
        )
        local_registry.register(
            strawberry_type=strawberry_type,
            sqlalchemy_model=model,
        )
        binding = local_registry.freeze()[0]
        return binding.sqlalchemy_model, tuple(
            field.name
            for field in binding.fields
        )  # fmt: skip

    with ThreadPoolExecutor(max_workers=16) as pool:
        results = list(pool.map(compile_registry, range(200)))

    assert results[::2] == [(ConcurrentAlpha, ("id", "alpha"))] * 100
    assert results[1::2] == [(ConcurrentBeta, ("id", "beta"))] * 100


def test_shared_plan_cache_and_independent_facades_are_thread_safe() -> None:
    """
    Проверить совместное использование кеша из разных потоков.
    """

    alpha_registry = TypeRegistry()
    alpha_registry.register(
        strawberry_type=ConcurrentAlphaType,
        sqlalchemy_model=ConcurrentAlpha,
    )
    beta_registry = TypeRegistry()
    beta_registry.register(
        strawberry_type=ConcurrentBetaType,
        sqlalchemy_model=ConcurrentBeta,
    )
    shared_cache = PlanCache(max_size=8)
    alpha_planner = SelectionPlanner(
        type_registry=alpha_registry,
        cache=shared_cache,
    )
    beta_planner = SelectionPlanner(
        type_registry=beta_registry,
        cache=shared_cache,
    )

    def compile_statement(index: int) -> tuple[str, str, str]:
        """
        Собрать SQL в рабочем потоке.
        """

        model: type[ConcurrentAlpha] | type[ConcurrentBeta]
        if index % 2 == 0:
            registry = alpha_registry
            model = ConcurrentAlpha
            plan = alpha_planner.plan(
                info=_info("alpha"),
                root_type=ConcurrentAlphaType,
            )
            expected_field = "alpha"
        else:
            registry = beta_registry
            model = ConcurrentBeta
            plan = beta_planner.plan(
                info=_info("beta"),
                root_type=ConcurrentBetaType,
            )
            expected_field = "beta"

        facade = GraphSQL(model, plan, type_registry=registry)
        filtered = facade.apply_where(where_clause=model.id > 0)
        assert facade.spec.predicates == ()
        return str(filtered.statement()), expected_field, plan.fingerprint

    with ThreadPoolExecutor(max_workers=16) as pool:
        results = list(pool.map(compile_statement, range(400)))

    alpha_results = results[::2]
    beta_results = results[1::2]
    assert len({
        sql
        for sql, _field, _fingerprint in alpha_results
    }) == 1  # fmt: skip
    assert len({
        sql
        for sql, _field, _fingerprint in beta_results
    }) == 1  # fmt: skip
    assert (
        len({
            fingerprint
            for _sql, _field, fingerprint in alpha_results
        }) == 1
    )  # fmt: skip
    assert len({
        fingerprint
        for _sql, _field, fingerprint in beta_results
    }) == 1  # fmt: skip
    assert all(
        "concurrent_alpha" in sql and "concurrent_beta" not in sql
        for sql, _, _ in alpha_results
    )
    assert all(
        "concurrent_beta" in sql and "concurrent_alpha" not in sql
        for sql, _, _ in beta_results
    )
    assert shared_cache.stats().size == 2
