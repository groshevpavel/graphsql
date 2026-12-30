#!/usr/bin/env python3
"""Reproducible CPU and peak-allocation release benchmark for GraphSQL."""

from __future__ import annotations

import gc
import json
import time
import argparse
import statistics
import tracemalloc

from dataclasses import asdict, dataclass
from types import SimpleNamespace
from typing import Annotated, Any

import strawberry

from sqlalchemy import ForeignKey, Integer, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from graphsql import (
    CompiledResultMapper,
    SelectionPlanner,
    TypeRegistry,
    auto_resolve,
    join,
)


class Base(DeclarativeBase):
    """
    Основа моделей для замеров.
    """

    pass


class WideRecord(Base):
    """
    Модель с широким набором столбцов.
    """

    __tablename__ = "graphsql_benchmark_wide"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    value_00: Mapped[str] = mapped_column(String(length=16))
    value_01: Mapped[str] = mapped_column(String(length=16))
    value_02: Mapped[str] = mapped_column(String(length=16))
    value_03: Mapped[str] = mapped_column(String(length=16))
    value_04: Mapped[str] = mapped_column(String(length=16))
    value_05: Mapped[str] = mapped_column(String(length=16))
    value_06: Mapped[str] = mapped_column(String(length=16))
    value_07: Mapped[str] = mapped_column(String(length=16))
    value_08: Mapped[str] = mapped_column(String(length=16))
    value_09: Mapped[str] = mapped_column(String(length=16))
    value_10: Mapped[str] = mapped_column(String(length=16))
    value_11: Mapped[str] = mapped_column(String(length=16))
    value_12: Mapped[str] = mapped_column(String(length=16))
    value_13: Mapped[str] = mapped_column(String(length=16))
    value_14: Mapped[str] = mapped_column(String(length=16))
    value_15: Mapped[str] = mapped_column(String(length=16))
    value_16: Mapped[str] = mapped_column(String(length=16))
    value_17: Mapped[str] = mapped_column(String(length=16))
    value_18: Mapped[str] = mapped_column(String(length=16))
    value_19: Mapped[str] = mapped_column(String(length=16))
    value_20: Mapped[str] = mapped_column(String(length=16))
    value_21: Mapped[str] = mapped_column(String(length=16))
    value_22: Mapped[str] = mapped_column(String(length=16))
    value_23: Mapped[str] = mapped_column(String(length=16))


class DeepRoot(Base):
    """
    Корень вложенной выборки.
    """

    __tablename__ = "graphsql_benchmark_deep_root"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    children: Mapped[list[DeepChild]] = relationship(back_populates="root")


class DeepChild(Base):
    """
    Второй уровень выборки.
    """

    __tablename__ = "graphsql_benchmark_deep_child"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    root_id: Mapped[int] = mapped_column(
        ForeignKey(column="graphsql_benchmark_deep_root.id")
    )
    root: Mapped[DeepRoot] = relationship(back_populates="children")
    grandchildren: Mapped[list[DeepGrandchild]] = relationship(
        back_populates="child"
    )


class DeepGrandchild(Base):
    """
    Третий уровень выборки.
    """

    __tablename__ = "graphsql_benchmark_deep_grandchild"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    child_id: Mapped[int] = mapped_column(
        ForeignKey(column="graphsql_benchmark_deep_child.id")
    )
    child: Mapped[DeepChild] = relationship(back_populates="grandchildren")
    leaves: Mapped[list[DeepLeaf]] = relationship(back_populates="grandchild")


class DeepLeaf(Base):
    """
    Конечная модель выборки.
    """

    __tablename__ = "graphsql_benchmark_deep_leaf"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    grandchild_id: Mapped[int] = mapped_column(
        ForeignKey(column="graphsql_benchmark_deep_grandchild.id")
    )
    value: Mapped[str] = mapped_column(String(length=16))
    grandchild: Mapped[DeepGrandchild] = relationship(back_populates="leaves")


registry = TypeRegistry()


@auto_resolve(
    sqlalchemy_model=WideRecord,
    type_registry=registry,
)
@strawberry.type
class WideRecordType:
    """
    Проекция широкой записи.
    """

    id: int
    value_00: str
    value_01: str
    value_02: str
    value_03: str
    value_04: str
    value_05: str
    value_06: str
    value_07: str
    value_08: str
    value_09: str
    value_10: str
    value_11: str
    value_12: str
    value_13: str
    value_14: str
    value_15: str
    value_16: str
    value_17: str
    value_18: str
    value_19: str
    value_20: str
    value_21: str
    value_22: str
    value_23: str


@auto_resolve(
    sqlalchemy_model=DeepLeaf,
    type_registry=registry,
)
@strawberry.type
class DeepLeafType:
    """
    Проекция конечного узла.
    """

    id: int
    value: str


@auto_resolve(
    sqlalchemy_model=DeepGrandchild,
    type_registry=registry,
)
@strawberry.type
class DeepGrandchildType:
    """
    Проекция третьего уровня.
    """

    id: int
    leaves: Annotated[
        list[DeepLeafType],
        join(
            table_name="graphsql_benchmark_deep_leaf",
            relationship_attr="leaves",
        ),
    ]


@auto_resolve(
    sqlalchemy_model=DeepChild,
    type_registry=registry,
)
@strawberry.type
class DeepChildType:
    """
    Проекция второго уровня.
    """

    id: int
    grandchildren: Annotated[
        list[DeepGrandchildType],
        join(
            table_name="graphsql_benchmark_deep_grandchild",
            relationship_attr="grandchildren",
        ),
    ]


@auto_resolve(
    sqlalchemy_model=DeepRoot,
    type_registry=registry,
)
@strawberry.type
class DeepRootType:
    """
    Проекция корня.
    """

    id: int
    children: Annotated[
        list[DeepChildType],
        join(
            table_name="graphsql_benchmark_deep_child",
            relationship_attr="children",
        ),
    ]


@dataclass
class FieldNode:
    """
    Поле синтетического запроса.
    """

    name: str
    selections: list[FieldNode]


@dataclass(frozen=True)
class BenchmarkResult:
    """
    Метрики затрат процессора и памяти.
    """

    wide_cold_cpu_us: float
    wide_cached_cpu_us: float
    deep_cold_cpu_us: float
    large_map_cpu_us_per_item: float
    large_map_peak_bytes_per_item: float
    large_items: int


THRESHOLDS = {
    "wide_cold_cpu_us": 1500.0,
    "wide_cached_cpu_us": 400.0,
    "deep_cold_cpu_us": 1500.0,
    "large_map_cpu_us_per_item": 150.0,
    "large_map_peak_bytes_per_item": 5000.0,
    "cached_to_cold_ratio": 0.75,
}


def _info(*fields: FieldNode) -> SimpleNamespace:
    """
    Сформировать вход планировщика.
    """

    return SimpleNamespace(
        selected_fields=[
            FieldNode(
                name="root",
                selections=list(fields),
            )
        ]
    )


def _wide_info() -> SimpleNamespace:
    """
    Выбрать столбцы широкой записи.
    """

    return _info(
        FieldNode(
            name="id",
            selections=[],
        ),
        *(
            FieldNode(
                name=f"value_{index:02d}",
                selections=[],
            )
            for index in range(24)
        ),
    )


def _deep_info() -> SimpleNamespace:
    """
    Собрать запрос с вложенными фрагментами.
    """

    return _info(
        FieldNode(
            name="children",
            selections=[
                FieldNode(
                    name="grandchildren",
                    selections=[
                        FieldNode(
                            name="leaves",
                            selections=[
                                FieldNode(
                                    name="id",
                                    selections=[],
                                ),
                                FieldNode(
                                    name="value",
                                    selections=[],
                                ),
                            ],
                        )
                    ],
                )
            ],
        )
    )


def _median_cpu_seconds(
    operation: Any,
    iterations: int,
    rounds: int = 5,
) -> float:
    """
    Получить медианное время одного вызова.
    """

    samples: list[float] = []
    for _ in range(rounds):
        gc.collect()
        started = time.process_time()
        for _ in range(iterations):
            operation()
        samples.append((time.process_time() - started) / iterations)

    return statistics.median(samples)


def run_benchmark(
    *,
    plan_iterations: int = 500,
    large_items: int = 5000,
) -> BenchmarkResult:
    """
    Измерить планирование и преобразование пакета объектов.
    """

    planner = SelectionPlanner(type_registry=registry)
    wide_info = _wide_info()
    deep_info = _deep_info()
    wide_plan = planner.plan(
        info=wide_info,
        root_type=WideRecordType,
    )

    wide_cold = _median_cpu_seconds(
        operation=lambda: planner.plan(
            info=wide_info,
            root_type=WideRecordType,
            use_cache=False,
        ),
        iterations=plan_iterations,
    )
    wide_cached = _median_cpu_seconds(
        operation=lambda: planner.plan(
            info=wide_info,
            root_type=WideRecordType,
        ),
        iterations=plan_iterations * 5,
    )
    deep_cold = _median_cpu_seconds(
        operation=lambda: planner.plan(
            info=deep_info,
            root_type=DeepRootType,
            use_cache=False,
        ),
        iterations=plan_iterations,
    )

    values = {
        f"value_{index:02d}": f"v-{index}"
        for index in range(24)
    }  # fmt: skip
    objects = [
        WideRecord(
            id=index,
            **values,
        )
        for index in range(large_items)
    ]
    mapper = CompiledResultMapper(
        plan=wide_plan,
        registry=registry,
    )
    mapper.map_many(orm_objects=objects[:10])
    map_cpu = _median_cpu_seconds(
        operation=lambda: mapper.map_many(orm_objects=objects),
        iterations=1,
        rounds=3,
    )

    gc.collect()
    tracemalloc.start()
    converted = mapper.map_many(orm_objects=objects)
    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    if len(converted) != large_items:
        raise RuntimeError("Mapper benchmark changed result cardinality")

    return BenchmarkResult(
        wide_cold_cpu_us=wide_cold * 1_000_000,
        wide_cached_cpu_us=wide_cached * 1_000_000,
        deep_cold_cpu_us=deep_cold * 1_000_000,
        large_map_cpu_us_per_item=map_cpu * 1_000_000 / large_items,
        large_map_peak_bytes_per_item=peak_bytes / large_items,
        large_items=large_items,
    )


def _failures(result: BenchmarkResult) -> list[str]:
    """
    Перечислить превышения порогов.
    """

    values = asdict(result)
    failures = [
        f"{name}={values[name]:.2f} exceeds {limit:.2f}"
        for name, limit in THRESHOLDS.items()
        if name != "cached_to_cold_ratio" and values[name] > limit
    ]
    ratio = result.wide_cached_cpu_us / result.wide_cold_cpu_us
    if ratio > THRESHOLDS["cached_to_cold_ratio"]:
        failures.append(
            f"cached_to_cold_ratio={ratio:.3f} exceeds "
            f"{THRESHOLDS['cached_to_cold_ratio']:.3f}"
        )

    return failures


def main() -> int:
    """
    Вывести метрики и завершиться с кодом проверки.
    """

    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--check",
        action="store_true",
        help="fail when a release threshold is exceeded",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="emit machine-readable JSON",
    )
    parser.add_argument(
        "--plan-iterations",
        type=int,
        default=500,
    )
    parser.add_argument(
        "--large-items",
        type=int,
        default=5000,
    )
    args = parser.parse_args()

    result = run_benchmark(
        plan_iterations=args.plan_iterations,
        large_items=args.large_items,
    )
    failures = _failures(result=result)
    payload = {
        **asdict(result),
        "wide_cached_to_cold_ratio": result.wide_cached_cpu_us
        / result.wide_cold_cpu_us,
        "thresholds": THRESHOLDS,
        "failures": failures,
    }
    if args.json:
        print(
            json.dumps(
                payload,
                indent=2,
                sort_keys=True,
            )
        )
    else:
        for name, value in payload.items():
            if name not in {"thresholds", "failures"}:
                print(f"{name}: {value:.3f}")
        for failure in failures:
            print(f"FAIL: {failure}")

    return 1 if args.check and failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
