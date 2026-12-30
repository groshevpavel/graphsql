"""Type registry with performance optimizations and strict typing."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Iterator, MutableMapping
from threading import RLock
from types import UnionType
from typing import (
    TYPE_CHECKING,
    Any,
    TypeVar,
    Union,
    cast,
    get_args,
    get_origin,
    get_type_hints,
)

from sqlalchemy import inspect as sa_inspect
from strawberry.types.private import is_private

from .exceptions import ConfigurationError
from .logger import get_logger
from .markers import ColumnMarker, JoinMarker
from .types import FieldBinding, FieldMetadata, TypeBinding


if TYPE_CHECKING:
    from collections.abc import Set

logger = get_logger(__name__)

T = TypeVar("T")


class _LRUCache(MutableMapping[Any, Any]):
    """
    A bounded cache that also accepts unhashable keys.
    """

    def __init__(
        self,
        maxsize: int = 128,
    ) -> None:
        """
        Set the maximum number of entries.
        """

        self._maxsize = maxsize
        self._data: OrderedDict[tuple[int, Any], tuple[Any, Any]] = (
            OrderedDict()
        )
        self._lock = RLock()

    @staticmethod
    def _cache_key(key: Any) -> tuple[int, Any]:
        """
        Choose a cache key based on the value or the object's identity.
        """

        try:
            hash(key)
        except TypeError:
            return (1, id(key))

        return (0, key)

    def __getitem__(
        self,
        key: Any,
    ) -> Any:
        """
        Retrieve an entry and update its access order.
        """

        cache_key = self._cache_key(key=key)
        with self._lock:
            try:
                original_key, value = self._data.pop(cache_key)
            except KeyError:
                raise KeyError(key) from None
            self._data[cache_key] = (original_key, value)
            return value

    def __setitem__(
        self,
        key: Any,
        value: Any,
    ) -> None:
        """
        Store an entry and enforce the capacity limit.
        """

        cache_key = self._cache_key(key=key)
        with self._lock:
            self._data.pop(cache_key, None)
            self._data[cache_key] = (key, value)
            if len(self._data) > self._maxsize:
                self._data.popitem(last=False)

    def __delitem__(
        self,
        key: Any,
    ) -> None:
        """
        Remove the entry for a key.
        """

        cache_key = self._cache_key(key=key)
        with self._lock:
            try:
                del self._data[cache_key]
            except KeyError:
                raise KeyError(key) from None

    def __iter__(self) -> Iterator[Any]:
        """
        Iterate over a snapshot of the original keys.
        """

        with self._lock:
            return iter(
                tuple(
                    original_key
                    for original_key, _value in self._data.values()
                )
            )  # fmt: skip

    def __len__(self) -> int:
        """
        Return the number of entries.
        """

        with self._lock:
            return len(self._data)

    def clear(self) -> None:
        """
        Remove all cached entries.
        """

        with self._lock:
            self._data.clear()

    def __contains__(
        self,
        key: Any,
    ) -> bool:
        """
        Check whether the cache contains the key.
        """

        with self._lock:
            return self._cache_key(key=key) in self._data


# LRU caches for expensive operations
_type_hints_cache = _LRUCache(maxsize=256)
_marker_cache = _LRUCache(maxsize=512)


class TypeRegistry:
    """
    A registry of Strawberry projections and their SQLAlchemy model bindings.

    Register types during schema setup. After validation, the registry is frozen
    so queries can share the compiled bindings.
    """

    def __init__(self) -> None:
        """
        Create an independent registry that accepts new mappings.
        """

        self._types: dict[type[Any], tuple[FieldMetadata, ...]] = {}
        self._sqlalchemy_map: dict[type[Any], type[Any]] = {}
        self._reverse_map: dict[type[Any], tuple[type[Any], ...]] = {}
        self._bindings: dict[type[Any], TypeBinding] = {}
        self._cache_identity = object()
        self._revision = 0
        self._is_frozen = False
        self._lock = RLock()
        logger.debug("TypeRegistry initialized")

    @property
    def revision(self) -> int:
        """
        Return the current revision of the registered mappings.
        """

        return self._revision

    @property
    def is_frozen(self) -> bool:
        """
        Return whether the registry is closed to further registration.
        """

        return self._is_frozen

    def register(
        self,
        strawberry_type: type[T],
        sqlalchemy_model: type[Any] | None = None,
        manual_fields: Set[str] | None = None,
    ) -> tuple[FieldMetadata, ...]:
        """
        Register a projection and inspect its annotated fields.
        """

        with self._lock:
            if self._is_frozen:
                raise ConfigurationError(
                    f"Registry frozen for {strawberry_type.__name__}. "
                    "Register all Strawberry types before startup validation."
                )
            if strawberry_type in self._types:
                logger.debug(f"Cache hit for {strawberry_type.__name__}")
                return self._types[strawberry_type]

            manual_fields = manual_fields or set()
            logger.info(f"Registering type: {strawberry_type.__name__}")

            metadata_tuple = tuple(
                self._analyze_type(
                    strawberry_type=strawberry_type,
                    manual_fields=manual_fields,
                )
            )
            self._types[strawberry_type] = metadata_tuple

            if sqlalchemy_model:
                self._sqlalchemy_map[strawberry_type] = sqlalchemy_model
                projections = self._reverse_map.get(sqlalchemy_model, ())
                self._reverse_map[sqlalchemy_model] = (
                    *projections,
                    strawberry_type,
                )
                logger.debug(
                    f"Mapped {strawberry_type!r} to {sqlalchemy_model!r}"
                )

            self._invalidate_compilation()
            logger.info(
                f"Registered {strawberry_type.__name__}: {len(metadata_tuple)}"
            )
            return metadata_tuple

    def replace_fields(
        self,
        strawberry_type: type[Any],
        metadata: tuple[FieldMetadata, ...],
    ) -> None:
        """
        Replace field metadata and invalidate the compiled bindings.
        """

        with self._lock:
            if self._is_frozen:
                raise ConfigurationError(
                    f"Registry frozen for {strawberry_type.__name__}"
                )
            if strawberry_type not in self._types:
                raise ConfigurationError(
                    f"Type {strawberry_type.__name__} is not registered"
                )
            self._types[strawberry_type] = metadata
            self._invalidate_compilation()

    def get_fields(
        self,
        strawberry_type: type[T],
    ) -> tuple[FieldMetadata, ...]:
        """
        Return the field metadata for a registered Strawberry type.
        """

        return self._types.get(strawberry_type, ())

    def get_registered_types(self) -> tuple[type[Any], ...]:
        """
        List the registered Strawberry types.
        """

        return tuple(self._types)

    def get_sqlalchemy_models(self) -> tuple[type[Any], ...]:
        """
        Return the SQLAlchemy models registered for the Strawberry types.
        """

        return tuple(self._sqlalchemy_map.values())

    def get_sqlalchemy_model(
        self,
        strawberry_type: type[T],
    ) -> type[Any] | None:
        """
        Look up the SQLAlchemy model for a Strawberry projection.
        """

        return self._sqlalchemy_map.get(strawberry_type)

    def get_strawberry_type(
        self,
        sqlalchemy_model: type[Any],
    ) -> type[Any] | None:
        """
        Return the model's only registered projection, or None if there is no
        unique match.
        """

        projections = self._reverse_map.get(sqlalchemy_model, ())

        return projections[0] if len(projections) == 1 else None

    def get_strawberry_types(
        self,
        sqlalchemy_model: type[Any],
    ) -> tuple[type[Any], ...]:
        """
        List all Strawberry projections registered for a model.
        """

        return self._reverse_map.get(sqlalchemy_model, ())

    def get_binding(
        self,
        strawberry_type: type[Any],
    ) -> TypeBinding:
        """
        Return the compiled binding for a Strawberry type.
        """

        if not self._bindings:
            self.compile()

        try:
            return self._bindings[strawberry_type]
        except KeyError as exc:
            raise ConfigurationError(
                f"Type {strawberry_type.__name__} has no compiled binding"
            ) from exc

    def compile(self) -> tuple[TypeBinding, ...]:
        """
        Validate and compile all registered type mappings.
        """

        with self._lock:
            if self._bindings and len(self._bindings) == len(self._types):
                return tuple(self._bindings.values())

            errors: list[str] = []
            compiled: dict[type[Any], TypeBinding] = {}
            for strawberry_type, metadata in self._types.items():
                sqlalchemy_model = self._sqlalchemy_map.get(strawberry_type)
                if sqlalchemy_model is None:
                    errors.append(f"No model for {strawberry_type.__name__}")
                    continue
                binding = self._compile_type(
                    strawberry_type=strawberry_type,
                    sqlalchemy_model=sqlalchemy_model,
                    metadata=metadata,
                    errors=errors,
                )
                if binding is not None:
                    compiled[strawberry_type] = binding

            if errors:
                details = "\n".join(
                    f"- {error}"
                    for error in errors
                )  # fmt: skip
                raise ConfigurationError(
                    f"Schema compilation failed:\n{details}"
                )

            self._bindings = compiled
            return tuple(compiled.values())

    def freeze(self) -> tuple[TypeBinding, ...]:
        """
        Compile the bindings and prevent further changes to the registry.
        """

        with self._lock:
            bindings = self.compile()
            self._is_frozen = True
            return bindings

    def clear(self) -> None:
        """
        Clear registered types and their cached mappings.
        """

        with self._lock:
            self._types.clear()
            self._sqlalchemy_map.clear()
            self._reverse_map.clear()
            self._bindings.clear()
            self._revision += 1
            self._is_frozen = False
            _type_hints_cache.clear()
            _marker_cache.clear()
            logger.info("Registry cleared")

    def _invalidate_compilation(self) -> None:
        """
        Advance the registry revision and discard compiled bindings.
        """

        self._bindings.clear()
        self._revision += 1

    @staticmethod
    def _resolve_column_attribute(
        mapper: Any,
        model: type[Any],
        column_name: str,
    ) -> Any | None:
        """
        Resolve a model attribute key or database column name.
        """

        if column_name in mapper.column_attrs:
            return getattr(model, column_name, None)

        for column_property in mapper.column_attrs:
            if any(
                column.name == column_name
                for column in column_property.columns
            ):  # fmt: skip
                return getattr(model, column_property.key, None)

        return None

    def _compile_type(
        self,
        strawberry_type: type[Any],
        sqlalchemy_model: type[Any],
        metadata: tuple[FieldMetadata, ...],
        errors: list[str],
    ) -> TypeBinding | None:
        """
        Validate the fields and assemble the bindings of one type.
        """

        try:
            mapper = sa_inspect(subject=sqlalchemy_model)
        except Exception as exc:
            errors.append(f"Cannot inspect {sqlalchemy_model.__name__}: {exc}")
            return None

        column_names = set(mapper.column_attrs.keys())
        relationships = {
            relationship.key: relationship
            for relationship in mapper.relationships
        }
        field_bindings: list[FieldBinding] = []

        for field_meta in metadata:
            context = f"{strawberry_type.__name__}.{field_meta.name}"
            self._validate_dependencies(
                context=context,
                field_meta=field_meta,
                column_names=column_names,
                relationships=relationships,
                errors=errors,
            )

            if field_meta.is_relationship:
                relationship_name = (
                    field_meta.relationship_attr or field_meta.name
                )
                relationship = relationships.get(relationship_name)
                if relationship is None:
                    errors.append(
                        f"{context}: unknown relation {relationship_name!r}"
                    )
                    continue

                relationship_attribute = getattr(
                    sqlalchemy_model, relationship_name
                )
                target_model = cast(type[Any], relationship.mapper.class_)
                relationship_uselist = bool(relationship.uselist)

                if field_meta.is_list != relationship_uselist:
                    errors.append(
                        f"{context}: cardinality mismatch. "
                        f"SQLAlchemy uselist={relationship_uselist}"
                    )

                actual_table = getattr(target_model, "__tablename__", None)
                if (
                    field_meta.join_table
                    and actual_table
                    and field_meta.join_table != actual_table
                ):
                    errors.append(f"{context}: expected table {actual_table!r}")

                target_strawberry_type = field_meta.target_strawberry_type
                if field_meta.flatten_column:
                    if relationship_uselist:
                        errors.append(
                            f"{context}: flatten requires a scalar relationship"
                        )
                    if not hasattr(target_model, field_meta.flatten_column):
                        errors.append(
                            f"{context}: {field_meta.flatten_column!r} "
                            f"does not exist on {target_model.__name__}"
                        )
                    target_strawberry_type = None
                else:
                    if target_strawberry_type is None:
                        errors.append(
                            f"{context}: missing relationship target type"
                        )
                    else:
                        declared_target_model = self._sqlalchemy_map.get(
                            target_strawberry_type
                        )
                        if declared_target_model is None:
                            errors.append(
                                f"{context}: target type is not registered"
                            )
                        elif declared_target_model is not target_model:
                            errors.append(
                                f"{context}: target model does not match "
                                f"{target_model.__name__}"
                            )

                field_bindings.append(
                    FieldBinding(
                        metadata=field_meta,
                        sqlalchemy_attribute=relationship_attribute,
                        target_strawberry_type=target_strawberry_type,
                        target_sqlalchemy_model=target_model,
                        relationship_uselist=relationship_uselist,
                    )
                )
                continue

            if field_meta.sqlalchemy_column:
                sqlalchemy_attribute = self._resolve_column_attribute(
                    mapper=mapper,
                    model=sqlalchemy_model,
                    column_name=field_meta.sqlalchemy_column,
                )
                if sqlalchemy_attribute is None:
                    errors.append(
                        f"{context}: no {field_meta.sqlalchemy_column!r} on "
                        f"{sqlalchemy_model.__name__}"
                    )
                    continue
            else:
                sqlalchemy_attribute = None

            field_bindings.append(
                FieldBinding(
                    metadata=field_meta,
                    sqlalchemy_attribute=sqlalchemy_attribute,
                )
            )

        return TypeBinding(
            strawberry_type=strawberry_type,
            sqlalchemy_model=sqlalchemy_model,
            fields=tuple(field_bindings),
        )

    def _validate_dependencies(
        self,
        context: str,
        field_meta: FieldMetadata,
        column_names: set[str],
        relationships: dict[str, Any],
        errors: list[str],
    ) -> None:
        """
        Check resolver dependencies against model columns and ancestor mappings.
        """

        for dependency in field_meta.depends_on:
            if "." not in dependency:
                if dependency not in column_names:
                    errors.append(
                        f"{context}: unknown dependency column {dependency!r}"
                    )
                continue

            relationship_name, column_name = dependency.split(".", 1)
            relationship = relationships.get(relationship_name)
            if relationship is None:
                errors.append(
                    f"{context}: missing relation {relationship_name!r}"
                )
                continue
            target_model = cast(type[Any], relationship.mapper.class_)
            try:
                target_mapper = sa_inspect(subject=target_model)
            except Exception as exc:
                errors.append(f"{context}: cannot inspect target: {exc}")
                continue
            if column_name not in target_mapper.column_attrs.keys():
                errors.append(
                    f"{context}: missing dependency column {column_name!r}"
                )

        for parent_dependency in field_meta.parent_depends_on:
            try:
                parent_mapper = sa_inspect(subject=parent_dependency.model)
            except Exception as exc:
                errors.append(f"{context}: cannot inspect parent: {exc}")
                continue
            parent_columns = set(parent_mapper.column_attrs.keys())
            for column_name in parent_dependency.columns:
                if column_name not in parent_columns:
                    errors.append(
                        f"{context}: missing parent column {column_name!r} on "
                        f"{parent_dependency.model.__name__}"
                    )

    def _get_cached_type_hints(
        self,
        cls: type[Any],
    ) -> dict[str, Any]:
        """
        Read type hints through the registry's annotation cache.
        """

        try:
            return cast(dict[str, Any], _type_hints_cache[cls])
        except KeyError:
            pass

        try:
            hints = get_type_hints(
                obj=cls,
                include_extras=True,
            )
        except Exception as e:
            logger.warning(f"get_type_hints failed for {cls.__name__}: {e}")
            hints = getattr(cls, "__annotations__", {})

        _type_hints_cache[cls] = hints

        return hints

    def _analyze_type(
        self,
        strawberry_type: type[T],
        manual_fields: Set[str],
    ) -> list[FieldMetadata]:
        """
        Inspect annotated fields and resolver methods on a Strawberry type.
        """

        fields: list[FieldMetadata] = []
        all_hints = self._get_all_hints(strawberry_type=strawberry_type)

        # A resolver can be declared entirely by a method. Its return type
        # does not imply a SQL column or a relationship.
        for name in sorted(manual_fields):
            all_hints.setdefault(name, Any)

        for attr_name, annotation in all_hints.items():
            if is_private(annotation):
                continue

            is_manual = attr_name in manual_fields
            if is_manual:
                logger.debug(f"Field '{attr_name}' marked as manual")

            meta = self._create_metadata(
                attr_name=attr_name,
                annotation=annotation,
                is_manual=is_manual,
            )
            fields.append(meta)

        return fields

    def _get_all_hints(
        self,
        strawberry_type: type[Any],
    ) -> dict[str, Any]:
        """
        Combine type annotations across the inheritance hierarchy.
        """

        hints: dict[str, Any] = {}

        # Traverse MRO in reverse (base classes first)
        for base in reversed(strawberry_type.__mro__):
            if base is object or not hasattr(base, "__annotations__"):
                continue

            base_hints = self._get_cached_type_hints(base)
            hints.update(base_hints)

        # Filter private names
        return {
            k: v
            for k, v in hints.items()
            if not k.startswith("_")
        }  # fmt: skip

    def _extract_markers(
        self,
        annotation: Any,
    ) -> tuple[Any, tuple[Any, ...]]:
        """
        Extract the underlying type and markers from an annotation.
        """

        try:
            return cast(tuple[Any, tuple[Any, ...]], _marker_cache[annotation])
        except KeyError:
            pass

        origin = get_origin(annotation)

        # Handle Annotated types
        if (
            origin is not None
            and getattr(origin, "__name__", "") == "Annotated"
        ):
            args = get_args(annotation)
            if len(args) > 1:
                base_type = args[0]
                markers = args[1:]
                result = (base_type, markers)
                _marker_cache[annotation] = result
                return result

        result = (annotation, ())
        _marker_cache[annotation] = result

        return result

    def _unwrap_field_type(
        self,
        annotation: Any,
    ) -> tuple[bool, Any]:
        """
        Identify the element type and whether the field is a collection.
        """

        origin = get_origin(annotation)
        args = get_args(annotation)

        if origin is list:
            return True, args[0] if args else Any

        if origin in (Union, UnionType):
            non_null_args = tuple(
                arg
                for arg in args
                if arg is not type(None)
            )  # fmt: skip
            if len(non_null_args) == 1:
                return self._unwrap_field_type(annotation=non_null_args[0])

        return False, annotation

    def _create_metadata(
        self,
        attr_name: str,
        annotation: Any,
        is_manual: bool = False,
    ) -> FieldMetadata:
        """
        Build field metadata from the annotation and its markers.
        """

        base_type, markers = self._extract_markers(annotation=annotation)
        is_list, inner_type = self._unwrap_field_type(annotation=base_type)

        # Auto-detect relationship
        join_table, relationship_attr, secondary = self._detect_relationship(
            inner_type=inner_type,
            attr_name=attr_name,
        )

        # Apply markers
        sql_column: str | None = attr_name
        flatten_column: str | None = None

        for marker in markers:
            if isinstance(marker, ColumnMarker):
                sql_column = marker.column_name or attr_name

            elif isinstance(marker, JoinMarker):
                join_table = marker.table_name or join_table
                relationship_attr = (
                    marker.relationship_attr or relationship_attr or attr_name
                )
                secondary = marker.secondary_table or secondary
                if marker.is_list is not None:
                    is_list = marker.is_list

                if marker.flatten:
                    flatten_column = marker.flatten
                    # VALIDATION Variant A: flatten only for is_list=False
                    if is_list:
                        from .exceptions import ConfigurationError

                        raise ConfigurationError(
                            f"Field {attr_name!r}: "
                            "flatten requires a scalar relationship. "
                            f"Requested column: {flatten_column!r}. "
                            f"Remove is_list=True or remove flatten parameter."
                        )
                    logger.debug(
                        f"Flatten configured: {attr_name} <- {flatten_column}"
                    )

        # For relationships (non-flatten), remove sql_column
        if (join_table or relationship_attr) and not flatten_column:
            sql_column = None

        # For flatten fields, it is not a relationship in the traditional sense
        if flatten_column:
            sql_column = None  # No direct column, it is a joined column
            # Keep join_table and relationship_attr for the join

        # For manual fields without dependencies, clear mappings
        if is_manual:
            sql_column = None
            join_table = None
            relationship_attr = None
            flatten_column = None

        return FieldMetadata(
            name=attr_name,
            sqlalchemy_column=sql_column,
            join_table=join_table,
            secondary_table=secondary,
            relationship_attr=relationship_attr
            or (attr_name if join_table else None),
            is_list=is_list,
            resolver=None,
            is_manual_field=is_manual,
            flatten_column=flatten_column,
            target_strawberry_type=(
                cast(type[Any], inner_type)
                if (join_table or relationship_attr)
                and not flatten_column
                and isinstance(inner_type, type)
                else None
            ),
        )

    def _detect_relationship(
        self,
        inner_type: Any,
        attr_name: str,
    ) -> tuple[str | None, str | None, str | None]:
        """
        Infer a relationship from the annotated value type.
        """

        if inner_type in self._sqlalchemy_map:
            sa_model = self._sqlalchemy_map[inner_type]
            join_table = getattr(sa_model, "__tablename__", None)
            return join_table, attr_name, None

        return None, None, None


# Global registry instance
registry = TypeRegistry()
