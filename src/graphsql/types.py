"""Core types and metadata for GraphSQL with memory optimization.

This module defines the types used to plan queries and map results.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, NamedTuple, final


type FieldPath = tuple[str, ...]
type RelationshipCount = int
type ProjectionCount = int
type ArgumentName = str
type SerializedValue = str
type NormalizedArguments = tuple[tuple[ArgumentName, SerializedValue], ...]
type DirectiveName = str
type FieldName = str
type AttributeKey = str
type MapperIdentity = int
type ObjectIdentity = int

GRAPHSQL_FLATTEN_PREFIX = "__graphsql_flatten__"
GRAPHSQL_EXTRA_PREFIX = "__graphsql_extra__"


def flatten_label(field_name: str) -> str:
    """
    Построить метку скалярной проекции.
    """

    return f"{GRAPHSQL_FLATTEN_PREFIX}{field_name}"


def extra_label(field_name: str) -> str:
    """
    Построить метку дополнительного поля.
    """

    return f"{GRAPHSQL_EXTRA_PREFIX}{field_name}"


@final
class ExtraProjectionSpec(NamedTuple):
    """
    Настройки вычисляемой проекции SQL.
    """

    field_name: str
    label: str
    default: Any = None


@final
@dataclass(
    frozen=True,
    slots=True,
)
class FieldMetadata:
    """
    Описание поля схемы и его зависимостей.
    """

    name: str
    sqlalchemy_column: str | None = None
    join_table: str | None = None
    secondary_table: str | None = None
    relationship_attr: str | None = None
    is_list: bool = False
    resolver: Callable[..., Any] | None = None
    is_manual_field: bool = False
    depends_on: tuple[str, ...] = field(default_factory=tuple)
    parent_depends_on: tuple[ParentDependency, ...] = field(
        default_factory=tuple
    )
    flatten_column: str | None = None
    target_strawberry_type: type[Any] | None = None

    @property
    def is_computed(self) -> bool:
        """
        Проверить наличие пользовательского вычисления.
        """

        return self.resolver is not None or self.is_manual_field

    @property
    def is_relationship(self) -> bool:
        """
        Проверить привязку к связи.
        """

        return self.join_table is not None or self.relationship_attr is not None

    @property
    def is_flatten(self) -> bool:
        """
        Проверить проекцию одного связанного столбца.
        """

        return self.flatten_column is not None

    @property
    def is_scalar(self) -> bool:
        """
        Проверить привязку к простому столбцу.
        """

        return self.sqlalchemy_column is not None and not self.is_relationship

    def get_root_dependencies(self) -> frozenset[str]:
        """
        Собрать зависимости от собственной модели.
        """

        return frozenset(
            dep
            for dep in self.depends_on
            if "." not in dep
        )  # fmt: skip

    def get_related_dependencies(self) -> dict[str, frozenset[str]]:
        """
        Сгруппировать зависимости по связям.
        """

        related: dict[str, set[str]] = {}
        for dep in self.depends_on:
            if "." in dep:
                rel_attr, col_name = dep.split(".", 1)
                related.setdefault(rel_attr, set()).add(col_name)

        return {
            k: frozenset(v)
            for k, v in related.items()
        }  # fmt: skip


@final
@dataclass(
    frozen=True,
    slots=True,
)
class FieldBinding:
    """
    Проверенная привязка поля к атрибуту модели.
    """

    metadata: FieldMetadata
    sqlalchemy_attribute: Any = field(
        default=None,
        repr=False,
        compare=False,
    )
    target_strawberry_type: type[Any] | None = None
    target_sqlalchemy_model: type[Any] | None = None
    relationship_uselist: bool | None = None

    @property
    def name(self) -> str:
        """
        Получить имя поля Python.
        """

        return self.metadata.name


@final
@dataclass(
    frozen=True,
    slots=True,
)
class TypeBinding:
    """
    Набор проверенных привязок одного типа.
    """

    strawberry_type: type[Any]
    sqlalchemy_model: type[Any]
    fields: tuple[FieldBinding, ...]

    def get_field(
        self,
        field_name: str,
    ) -> FieldBinding:
        """
        Найти привязку по имени.
        """

        for binding in self.fields:
            if binding.name == field_name:
                return binding

        raise KeyError(field_name)


@final
@dataclass(
    frozen=True,
    slots=True,
)
class QueryLimits:
    """
    Ограничения сложности выборки и размера страницы.
    """

    max_depth: int = 10
    max_nodes: int = 500
    max_relationships: int = 50
    max_projections: int = 250
    max_page_size: int = 1000

    def __post_init__(self) -> None:
        """
        Проверить диапазоны лимитов.
        """

        if self.max_depth > 100:
            raise ValueError(
                "max_depth must not exceed the planner safety ceiling of 100"
            )

        positive = {
            "max_depth": self.max_depth,
            "max_nodes": self.max_nodes,
            "max_projections": self.max_projections,
            "max_page_size": self.max_page_size,
        }
        for name, value in positive.items():
            if value < 1:
                raise ValueError(f"{name} must be greater than 0")

        if self.max_relationships < 0:
            raise ValueError(
                "max_relationships must be greater than or equal to 0"
            )


DEFAULT_QUERY_LIMITS = QueryLimits()


@final
@dataclass(
    frozen=True,
    slots=True,
)
class FilterJoinSpec:
    """
    Путь обязательного соединения для фильтрации.
    """

    path: FieldPath
    is_outer: bool = False

    def __post_init__(self) -> None:
        """
        Проверить непустой путь связи.
        """

        if not self.path or any(
            not segment
            for segment in self.path
        ):  # fmt: skip
            raise ValueError(
                "FilterJoinSpec.path must contain non-empty relationship names"
            )


@final
@dataclass(
    frozen=True,
    slots=True,
)
class QuerySpec:
    """
    Параметры запроса, независимые от плана полей.
    """

    predicates: tuple[Any, ...] = field(default_factory=tuple)
    filter_joins: tuple[FilterJoinSpec, ...] = field(default_factory=tuple)
    ordering: tuple[Any, ...] = field(default_factory=tuple)
    limit: int | None = None
    offset: int | None = None
    extra_projections: tuple[Any, ...] = field(default_factory=tuple)
    result_transforms: tuple[Callable[[Any], Any], ...] = field(
        default_factory=tuple
    )
    count_transforms: tuple[Callable[[Any], Any], ...] = field(
        default_factory=tuple
    )

    def __post_init__(self) -> None:
        """
        Проверить значения пагинации.
        """

        if self.limit is not None and self.limit < 0:
            raise ValueError(
                "QuerySpec.limit must be greater than or equal to 0"
            )
        if self.offset is not None and self.offset < 0:
            raise ValueError(
                "QuerySpec.offset must be greater than or equal to 0"
            )


@final
@dataclass(
    frozen=True,
    slots=True,
)
class PlanCost:
    """
    Оценка сложности плана.
    """

    max_depth: int
    nodes: int
    relationships: RelationshipCount
    projections: ProjectionCount


@final
@dataclass(
    frozen=True,
    slots=True,
)
class FieldSelection:
    """
    Выбранное поле с путями схемы и ответа.
    """

    name: str
    response_name: str
    schema_path: FieldPath
    response_path: FieldPath
    binding: FieldBinding


@final
@dataclass(
    frozen=True,
    slots=True,
)
class SelectionNode:
    """
    Узел дерева выбранных полей.
    """

    schema_path: FieldPath
    response_path: FieldPath
    orm_path: FieldPath
    strawberry_type: type[Any]
    sqlalchemy_model: type[Any]
    relationship: FieldSelection | None = None
    is_list: bool | None = None
    scalar_fields: tuple[FieldSelection, ...] = field(default_factory=tuple)
    manual_fields: tuple[FieldSelection, ...] = field(default_factory=tuple)
    flatten_fields: tuple[FieldSelection, ...] = field(default_factory=tuple)
    children: tuple[SelectionNode, ...] = field(default_factory=tuple)
    missing_fields: tuple[str, ...] = field(default_factory=tuple)


@final
@dataclass(
    frozen=True,
    slots=True,
)
class QueryPlan:
    """
    План загрузки для конкретной выборки.
    """

    root: SelectionNode
    fingerprint: str
    cost: PlanCost
    registry_revision: int
    limits: QueryLimits
    pagination_items_field: str
    diagnostics: tuple[str, ...] = field(default_factory=tuple)


@final
@dataclass(
    frozen=True,
    slots=True,
)
class ParentDependency:
    """
    Столбцы родительской модели для резолвера.
    """

    model: type[Any]
    columns: tuple[str, ...]
    alias: str | None = None

    @property
    def prefix(self) -> str:
        """
        Выбрать префикс скрытого атрибута.
        """

        return self.alias or self.model.__name__
