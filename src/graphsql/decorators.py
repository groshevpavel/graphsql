"""Decorators for GraphSQL automatic resolver generation.

Provides @auto_resolve and @depends_on decorators for declarative configuration.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any, TypeVar

import strawberry

from sqlalchemy.orm.attributes import InstrumentedAttribute
from strawberry.types import Info
from strawberry.types.field import StrawberryField

from .exceptions import ConfigurationError
from .logger import get_logger
from .registry import TypeRegistry, registry
from .types import FieldMetadata, ParentDependency


logger = get_logger(__name__)

F = TypeVar("F", bound=Callable[..., Any])
T = TypeVar("T")


@dataclass(
    frozen=True,
    slots=True,
)
class _ManualFieldInfo:
    """
    Зависимости пользовательского резолвера.
    """

    depends_on: tuple[str, ...] = ()
    parent_depends_on: tuple[ParentDependency, ...] = ()


def _create_resolver(metadata: FieldMetadata) -> Callable[..., Any]:
    """
    Создать резолвер для уже загруженного значения.
    """

    def resolver(
        self: Any,
        _info: Info[Any, Any],
    ) -> Any:
        """
        Вернуть загруженное значение поля.
        """

        value = getattr(self, metadata.name, None)
        if value is None and metadata.sqlalchemy_column:
            value = getattr(self, f"_{metadata.sqlalchemy_column}", None)
        if value is None and metadata.is_relationship and metadata.is_list:
            return []

        return value

    return resolver


def depends_on(*columns: str) -> Callable[[F], F]:
    """
    Объявить столбцы, необходимые резолверу.
    """

    def decorator(func: F) -> F:
        # Store dependencies as function attributes
        """
        Сохранить зависимости на функции.
        """

        func._depends_on = columns  # type: ignore[attr-defined]
        logger.debug(
            f"Marked function '{func.__name__}' with dependencies: {columns}"
        )

        return func

    return decorator


def _extract_column_owner(column: Any) -> tuple[type[Any] | None, str | None]:
    """
    Определить модель и ключ атрибута.
    """

    if not isinstance(column, InstrumentedAttribute):
        return None, None

    model = getattr(column, "class_", None)
    key = getattr(column, "key", None)
    if model is None or key is None:
        return None, None

    return model, str(key)


def _normalize_parent_dependencies(
    columns: tuple[Any, ...],
    *,
    model: type[Any] | None = None,
    alias: str | None = None,
) -> ParentDependency:
    """
    Проверить принадлежность зависимостей одной модели.
    """

    if not columns:
        raise ConfigurationError(
            "depends_on_parent requires at least one column"
        )

    resolved_model = model
    names: list[str] = []

    for column in columns:
        if isinstance(column, str):
            if resolved_model is None:
                raise ConfigurationError("A column name requires model=...")
            names.append(column)
            continue

        column_model, column_name = _extract_column_owner(column=column)
        if column_model is None or column_name is None:
            raise ConfigurationError(
                "Use mapped attributes or names with an explicit model"
            )

        if resolved_model is None:
            resolved_model = column_model
        elif resolved_model is not column_model:
            raise ConfigurationError(
                f"expected columns from {resolved_model.__name__}, "
                f"got {column_model.__name__}.{column_name}"
            )

        names.append(column_name)

    if resolved_model is None:
        raise ConfigurationError(
            "depends_on_parent could not resolve parent model"
        )

    missing = [
        name
        for name in names
        if not hasattr(resolved_model, name)
    ]  # fmt: skip
    if missing:
        raise ConfigurationError(
            f"Unknown columns on {resolved_model.__name__}: {missing}"
        )

    return ParentDependency(
        model=resolved_model,
        columns=tuple(dict.fromkeys(names)),
        alias=alias,
    )


def depends_on_parent(
    *columns: Any,
    model: type[Any] | None = None,
    alias: str | None = None,
) -> Callable[[F], F]:
    """
    Указать столбцы вышестоящей модели.
    """

    dependency = _normalize_parent_dependencies(
        columns=columns,
        model=model,
        alias=alias,
    )

    def decorator(func: F) -> F:
        """
        Добавить зависимость от родителя.
        """

        existing = getattr(func, "_depends_on_parent", ())
        func._depends_on_parent = (  # type: ignore[attr-defined]
            *existing,
            dependency,
        )
        logger.debug(
            f"Marked function '{func.__name__}' with parent dependencies: "
            f"{dependency.model.__name__}.{dependency.columns}"
        )

        return func

    return decorator


def _get_manual_fields_from_class(
    cls: type[Any],
) -> dict[str, _ManualFieldInfo]:
    """
    Извлечь резолверы и их зависимости из определения типа.
    """

    manual_fields: dict[str, _ManualFieldInfo] = {}

    def build_info(source: Any) -> _ManualFieldInfo:
        """
        Прочитать декларации зависимостей функции.
        """

        return _ManualFieldInfo(
            depends_on=tuple(getattr(source, "_depends_on", ())),
            parent_depends_on=tuple(getattr(source, "_depends_on_parent", ())),
        )

    # Strawberry keeps resolver methods on its type definition even when
    # their return types are absent from the class annotations.
    definition = getattr(cls, "__strawberry_definition__", None)
    for field in getattr(definition, "fields", ()):
        if field.base_resolver is not None and field.python_name:
            manual_fields[field.python_name] = build_info(
                field.base_resolver.wrapped_func
            )

    # Also handle fields encountered before Strawberry finishes decorating.
    for name, value in vars(cls).items():
        if (
            isinstance(value, StrawberryField)
            and value.base_resolver is not None
        ):
            if not getattr(value, "_auto_created", False):
                manual_fields[name] = build_info(
                    value.base_resolver.wrapped_func
                )

    return manual_fields


def auto_resolve(
    sqlalchemy_model: type[Any] | None = None,
    *,
    strict: bool = True,
    type_registry: TypeRegistry | None = None,
) -> Callable[[type[T]], type[T]]:
    """
    Зарегистрировать проекцию и связать поля с моделью.
    """

    target_registry = type_registry or registry

    def decorator(cls: type[T]) -> type[T]:
        """
        Зарегистрировать тип и настроить автоматические поля.
        """

        if strict and not sqlalchemy_model:
            raise ConfigurationError(
                f"Missing model for {cls.__name__} in strict mode"
            )

        # Collect manual fields with their dependencies
        manual_fields_info = _get_manual_fields_from_class(cls)
        manual_field_names = set(manual_fields_info.keys())

        logger.info(f"Manual fields on {cls.__name__}: {manual_field_names}")

        # Create dependency mappings for @depends_on fields
        mappings: dict[str, str] = {}
        for _field_name, info in manual_fields_info.items():
            for dep in info.depends_on:
                if "." not in dep:
                    private_field = f"_{dep}"
                else:
                    private_field = f"_{dep.replace('.', '_')}"
                mappings[dep] = private_field
                logger.debug(f"Dependency mapping: {dep} -> {private_field}")
            for parent_dep in info.parent_depends_on:
                for column_name in parent_dep.columns:
                    key = f"{parent_dep.model.__name__}.{column_name}"
                    private_field = f"_{parent_dep.prefix}_{column_name}"
                    mappings[key] = private_field
                    logger.debug(
                        f"Parent dependency mapping: {key} -> {private_field}"
                    )

        # Set on class for converter access
        cls._dependency_mappings = mappings  # type: ignore[attr-defined]

        # Register type
        metadata_list = target_registry.register(
            strawberry_type=cls,
            sqlalchemy_model=sqlalchemy_model,
            manual_fields=manual_field_names,
        )

        # Update metadata with dependency info through the registry API.
        updated_metadata: list[FieldMetadata] = []
        for meta in metadata_list:
            if meta.name in manual_fields_info:
                info = manual_fields_info[meta.name]
                meta = replace(
                    meta,
                    depends_on=info.depends_on,
                    parent_depends_on=info.parent_depends_on,
                )
            updated_metadata.append(meta)

        metadata_list = tuple(updated_metadata)
        target_registry.replace_fields(
            strawberry_type=cls,
            metadata=metadata_list,
        )

        # Create resolvers only for non-manual fields
        for meta in metadata_list:
            if meta.is_manual_field:
                logger.debug(f"Skipping manual field: {meta.name}")
                continue

            resolver = _create_resolver(metadata=meta)

            # Create strawberry.field with resolver
            field_def = strawberry.field(resolver=resolver)
            field_def._metadata = meta
            field_def._auto_created = True

            # Set field on class
            setattr(cls, meta.name, field_def)
            logger.debug(f"Created auto-resolver for: {meta.name}")

        return cls

    return decorator
