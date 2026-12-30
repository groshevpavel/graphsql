from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Annotated

import pytest
import strawberry

from sqlalchemy import ForeignKey, Integer, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

import graphsql
import graphsql.registry as registry_module

from graphsql import auto_resolve, column, depends_on, join
from graphsql.exceptions import ConfigurationError
from graphsql.registry import TypeRegistry, _LRUCache, registry
from graphsql.types import FieldMetadata, ParentDependency
from graphsql.validation import SchemaValidator, validate_schema


class Base(DeclarativeBase):
    """
    Основа тестовых моделей SQLAlchemy.
    """

    pass


class CacheValidationParent(Base):
    """
    Модель CacheValidationParent для проверки привязок.
    """

    __tablename__ = "test_graphsql_cache_validation_parent"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(length=32), nullable=False)
    children: Mapped[list[CacheValidationChild]] = relationship(
        back_populates="parent"
    )


class CacheValidationChild(Base):
    """
    Модель CacheValidationChild для проверки привязок.
    """

    __tablename__ = "test_graphsql_cache_validation_child"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    parent_id: Mapped[int] = mapped_column(
        ForeignKey(column="test_graphsql_cache_validation_parent.id")
    )
    value: Mapped[str | None] = mapped_column(String(length=32))
    parent: Mapped[CacheValidationParent] = relationship(
        back_populates="children"
    )


class AliasedColumnModel(Base):
    """
    Модель AliasedColumnModel для проверки привязок.
    """

    __tablename__ = "test_graphsql_aliased_column"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    public_name: Mapped[str] = mapped_column("db_name", String(length=32))


@auto_resolve(sqlalchemy_model=CacheValidationChild)
@strawberry.type
class CacheValidationChildType:
    """
    Проекция CacheValidationChildType для проверки привязок.
    """

    id: int
    value: str | None = None


@auto_resolve(sqlalchemy_model=CacheValidationParent)
@strawberry.type
class CacheValidationParentType:
    """
    Проекция CacheValidationParentType для проверки привязок.
    """

    if TYPE_CHECKING:
        _name: str

    id: int
    name: str
    children: Annotated[
        list[CacheValidationChildType],
        join(
            table_name="test_graphsql_cache_validation_child",
            relationship_attr="children",
        ),
    ]

    @strawberry.field
    @depends_on("name")
    def display_name(self) -> str:
        """
        Вернуть имя из скрытой зависимости.
        """

        return self._name


@strawberry.type
class IsolatedProjection:
    """
    Проекция IsolatedProjection для проверки привязок.
    """

    id: int


@strawberry.type
class CompiledChildProjection:
    """
    Проекция CompiledChildProjection для проверки привязок.
    """

    id: int


@strawberry.type
class CompiledParentProjection:
    """
    Проекция CompiledParentProjection для проверки привязок.
    """

    id: int
    children: Annotated[
        list[CompiledChildProjection],
        join(
            table_name="test_graphsql_cache_validation_child",
            relationship_attr="children",
        ),
    ]


@strawberry.type
class ProjectionOne:
    """
    Проекция ProjectionOne для проверки привязок.
    """

    id: int


@strawberry.type
class ProjectionTwo:
    """
    Проекция ProjectionTwo для проверки привязок.
    """

    id: int


@strawberry.type
class FrozenProjection:
    """
    Проекция FrozenProjection для проверки привязок.
    """

    id: int


@strawberry.type
class LateProjection:
    """
    Проекция LateProjection для проверки привязок.
    """

    id: int


@strawberry.type
class WrongChildProjection:
    """
    Проекция WrongChildProjection для проверки привязок.
    """

    id: int


@strawberry.type
class MismatchedParentProjection:
    """
    Проекция MismatchedParentProjection для проверки привязок.
    """

    id: int
    children: Annotated[
        list[WrongChildProjection],
        join(
            table_name="test_graphsql_cache_validation_child",
            relationship_attr="children",
            is_list=True,
        ),
    ]


@strawberry.type
class ValidProjection:
    """
    Проекция ValidProjection для проверки привязок.
    """

    id: int
    name: str


@strawberry.type
class DependencyProjection:
    """
    Проекция DependencyProjection для проверки привязок.
    """

    id: int
    computed: str


@strawberry.type
class InvalidFlattenProjection:
    """
    Проекция InvalidFlattenProjection для проверки привязок.
    """

    id: int
    child_value: Annotated[
        str | None,
        join(
            table_name="test_graphsql_cache_validation_child",
            relationship_attr="children",
            flatten="value",
        ),
    ] = None


@strawberry.type
class AliasedColumnProjection:
    """
    Проекция AliasedColumnProjection для проверки привязок.
    """

    id: int
    name: Annotated[str, column(name="db_name")]


def test_validator_checks_columns_and_dependencies() -> None:
    """
    Проверить диагностику зависимостей и связей.
    """

    validator = SchemaValidator()

    validator._validate_field(
        type_name="Parent",
        sa_model=CacheValidationParent,
        sa_columns={"id", "name"},
        sa_relationships={"children"},
        field_meta=FieldMetadata(
            name="missing_col",
            sqlalchemy_column="missing",
        ),
    )
    validator._validate_field(
        type_name="Parent",
        sa_model=CacheValidationParent,
        sa_columns={"id", "name"},
        sa_relationships={"children"},
        field_meta=FieldMetadata(
            name="bad_rel",
            relationship_attr="name",
        ),
    )
    validator._validate_field(
        type_name="Parent",
        sa_model=CacheValidationParent,
        sa_columns={"id", "name"},
        sa_relationships={"children"},
        field_meta=FieldMetadata(
            name="computed",
            is_manual_field=True,
            depends_on=("missing_dep",),
        ),
    )
    validator._validate_flatten_field(
        type_name="Parent",
        field_name="flatten_bad_rel",
        field_meta=FieldMetadata(
            name="flatten_bad_rel",
            join_table="test_graphsql_cache_validation_child",
            relationship_attr="missing_rel",
            flatten_column="value",
        ),
        parent_model=CacheValidationParent,
        parent_relationships={"children"},
    )
    validator._validate_flatten_field(
        type_name="Parent",
        field_name="flatten_bad_col",
        field_meta=FieldMetadata(
            name="flatten_bad_col",
            join_table="test_graphsql_cache_validation_child",
            relationship_attr="children",
            flatten_column="missing",
        ),
        parent_model=CacheValidationParent,
        parent_relationships={"children"},
    )

    error_types = {
        error.error_type
        for error in validator.errors
    }  # fmt: skip
    assert {
        "missing_column",
        "missing_relationship",
        "missing_dependency",
        "missing_flatten_relationship",
        "invalid_flatten_column",
    } <= error_types
    assert "GraphSQL Validation Failed" in validator._format_errors()


def test_schema_validator_validate_handles_missing_model_and_raise_flag(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Проверить мягкую проверку отсутствующей модели.
    """

    class UnknownType:
        """
        Тестовый объект UnknownType для проверки привязок.
        """

        pass

    validator = SchemaValidator()
    validator._validate_type(st_type=UnknownType)
    assert validator.errors[0].error_type == "missing_model"

    monkeypatch.setattr(
        "graphsql.validation.SchemaValidator.validate",
        lambda *_args, **_kwargs: False,
    )
    assert validate_schema(raise_on_error=False) is False


def test_schema_validator_validate_can_raise_configuration_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Проверить исключение при ошибке конфигурации.
    """

    def fail_validate(
        *_args: object,
        **_kwargs: object,
    ) -> None:
        """
        Воспроизвести ошибку проверки схемы.
        """

        raise ConfigurationError("boom")

    monkeypatch.setattr(SchemaValidator, "validate", fail_validate)
    try:
        validate_schema()
        raised = False
    except ConfigurationError:
        raised = True

    assert raised


def test_type_registry_instances_are_isolated() -> None:
    """
    Проверить изоляцию реестров.
    """

    first = TypeRegistry()
    second = TypeRegistry()

    first.register(
        strawberry_type=IsolatedProjection,
        sqlalchemy_model=CacheValidationParent,
    )

    assert first is not second
    assert first.get_fields(strawberry_type=IsolatedProjection)
    assert second.get_fields(strawberry_type=IsolatedProjection) == ()


def test_auto_resolve_can_target_explicit_registry() -> None:
    """
    Проверить регистрацию в выбранном реестре.
    """

    local_registry = TypeRegistry()

    @auto_resolve(
        sqlalchemy_model=CacheValidationParent,
        type_registry=local_registry,
    )
    @strawberry.type
    class ExplicitRegistryProjection:
        """
        Проекция ExplicitRegistryProjection для проверки привязок.
        """

        id: int
        name: str

    assert local_registry.get_fields(strawberry_type=ExplicitRegistryProjection)
    assert registry.get_fields(strawberry_type=ExplicitRegistryProjection) == ()


def test_registry_compiles_path_target_and_inferred_cardinality() -> None:
    """
    Проверить тип связи и её множественность.
    """

    local_registry = TypeRegistry()

    local_registry.register(
        strawberry_type=CompiledChildProjection,
        sqlalchemy_model=CacheValidationChild,
    )
    local_registry.register(
        strawberry_type=CompiledParentProjection,
        sqlalchemy_model=CacheValidationParent,
    )

    bindings = local_registry.compile()
    parent_binding = local_registry.get_binding(
        strawberry_type=CompiledParentProjection
    )
    child_field = parent_binding.get_field(field_name="children")

    assert len(bindings) == 2
    assert child_field.target_strawberry_type is CompiledChildProjection
    assert child_field.target_sqlalchemy_model is CacheValidationChild
    assert child_field.relationship_uselist is True


def test_registry_preserves_all_strawberry_projections_for_one_model() -> None:
    """
    Проверить несколько проекций одной модели.
    """

    local_registry = TypeRegistry()

    local_registry.register(
        strawberry_type=ProjectionOne,
        sqlalchemy_model=CacheValidationChild,
    )
    local_registry.register(
        strawberry_type=ProjectionTwo,
        sqlalchemy_model=CacheValidationChild,
    )

    assert local_registry.get_strawberry_types(
        sqlalchemy_model=CacheValidationChild
    ) == (ProjectionOne, ProjectionTwo)
    assert (
        local_registry.get_strawberry_type(
            sqlalchemy_model=CacheValidationChild
        )
        is None
    )


def test_registry_freeze_prevents_late_registration() -> None:
    """
    Проверить запрет регистрации после заморозки.
    """

    local_registry = TypeRegistry()

    local_registry.register(
        strawberry_type=FrozenProjection,
        sqlalchemy_model=CacheValidationParent,
    )
    local_registry.freeze()

    assert local_registry.is_frozen is True
    with pytest.raises(ConfigurationError, match="frozen"):
        local_registry.register(
            strawberry_type=LateProjection,
            sqlalchemy_model=CacheValidationChild,
        )


def test_registry_compile_rejects_relationship_target_model_mismatch() -> None:
    """
    Проверить отказ при несовпадении целевой модели.
    """

    local_registry = TypeRegistry()

    local_registry.register(
        strawberry_type=WrongChildProjection,
        sqlalchemy_model=CacheValidationParent,
    )
    local_registry.register(
        strawberry_type=MismatchedParentProjection,
        sqlalchemy_model=CacheValidationParent,
    )

    with pytest.raises(ConfigurationError, match="target model"):
        local_registry.compile()


def test_schema_validator_freezes_valid_explicit_registry() -> None:
    """
    Проверить заморозку корректной схемы.
    """

    local_registry = TypeRegistry()

    local_registry.register(
        strawberry_type=ValidProjection,
        sqlalchemy_model=CacheValidationParent,
    )

    validator = SchemaValidator(type_registry=local_registry)

    assert validator.validate(verbose=False) is True
    assert local_registry.is_frozen is True


def test_registry_compile_validates_all_dependency_kinds() -> None:
    """
    Проверить проверку всех видов зависимостей.
    """

    local_registry = TypeRegistry()
    metadata = local_registry.register(
        strawberry_type=DependencyProjection,
        sqlalchemy_model=CacheValidationParent,
        manual_fields={"computed"},
    )
    local_registry.replace_fields(
        strawberry_type=DependencyProjection,
        metadata=tuple(
            replace(
                field,
                depends_on=("missing_root", "children.missing_related"),
                parent_depends_on=(
                    ParentDependency(CacheValidationChild, ("missing_parent",)),
                ),
            )
            if field.name == "computed"
            else field
            for field in metadata
        ),
    )

    with pytest.raises(ConfigurationError) as exc_info:
        local_registry.compile()

    message = str(exc_info.value)
    assert "missing_root" in message
    assert "missing_related" in message
    assert "missing_parent" in message


def test_registry_compile_rejects_flatten_on_collection_relationship() -> None:
    """
    Проверить отказ от скалярной проекции списка.
    """

    local_registry = TypeRegistry()
    local_registry.register(
        strawberry_type=InvalidFlattenProjection,
        sqlalchemy_model=CacheValidationParent,
    )

    with pytest.raises(
        ConfigurationError, match="flatten requires a scalar relationship"
    ):
        local_registry.compile()


def test_registry_resolves_column_name_to_mapped_attribute() -> None:
    """
    Проверить сопоставление имени столбца с атрибутом.
    """

    local_registry = TypeRegistry()
    local_registry.register(
        strawberry_type=AliasedColumnProjection,
        sqlalchemy_model=AliasedColumnModel,
    )

    binding = local_registry.compile()[0].get_field(field_name="name")

    assert binding.sqlalchemy_attribute is AliasedColumnModel.public_name


def test_unfinished_noop_options_are_removed_from_api() -> None:
    """
    Проверить отказ от неподдерживаемых параметров.
    """

    assert not hasattr(graphsql, "depends_on_columns")
    assert not hasattr(graphsql, "DependsOnMarker")

    with pytest.raises(TypeError):
        depends_on("name", lazy_load=True)  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        auto_resolve(  # type: ignore[call-arg]
            sqlalchemy_model=CacheValidationParent,
            enable_batching=True,
        )


def test_registry_lru_preserves_hash_collisions_and_unhashable_identity() -> (
    None
):
    """
    Проверить коллизии ключей и нехешируемые объекты.
    """

    class CollidingKey:
        """
        Тестовый объект CollidingKey для проверки привязок.
        """

        def __hash__(self) -> int:
            """
            Вернуть общий хеш для воспроизведения коллизии.
            """

            return 1

    first = CollidingKey()
    second = CollidingKey()
    first_unhashable: list[str] = []
    second_unhashable: list[str] = []
    cache = _LRUCache(maxsize=4)

    cache[first] = "first"
    cache[second] = "second"
    cache[first_unhashable] = "first-unhashable"
    cache[second_unhashable] = "second-unhashable"

    assert cache[first] == "first"
    assert cache[second] == "second"
    assert cache[first_unhashable] == "first-unhashable"
    assert cache[second_unhashable] == "second-unhashable"


def test_registry_cached_reads_do_not_use_contains_then_get(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Проверить атомарное чтение кеша.
    """

    class ClearOnContainsCache(_LRUCache):
        """
        Модель ClearOnContainsCache для проверки привязок.
        """

        contains_calls = 0

        def __contains__(
            self,
            key: object,
        ) -> bool:
            """
            Сымитировать очистку во время проверки ключа.
            """

            self.contains_calls += 1
            result = super().__contains__(key)
            self.clear()
            return result

    hints_cache = ClearOnContainsCache()
    marker_cache = ClearOnContainsCache()
    hints_cache[CacheValidationParentType] = {"id": int}
    annotation = Annotated[str, column(name="name")]
    marker_cache[annotation] = (str, ())
    monkeypatch.setattr(registry_module, "_type_hints_cache", hints_cache)
    monkeypatch.setattr(registry_module, "_marker_cache", marker_cache)
    local_registry = TypeRegistry()

    assert local_registry._get_cached_type_hints(CacheValidationParentType) == {
        "id": int
    }
    assert local_registry._extract_markers(annotation=annotation) == (str, ())
    assert hints_cache.contains_calls == 0
    assert marker_cache.contains_calls == 0
