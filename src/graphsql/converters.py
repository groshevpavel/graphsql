"""Compiled, path-aware ORM and SQLAlchemy Row result mapping."""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, TypeVar, cast

from sqlalchemy import inspect as sa_inspect

from .exceptions import ConversionError
from .logger import get_logger
from .types import (
    AttributeKey,
    ExtraProjectionSpec,
    FieldBinding,
    FieldName,
    FieldSelection,
    MapperIdentity,
    ObjectIdentity,
    QueryPlan,
    SelectionNode,
    flatten_label,
)


if TYPE_CHECKING:
    from .registry import TypeRegistry


logger = get_logger(__name__)
T = TypeVar("T")


def _get_loaded_attributes(
    orm_obj: Any,
    *,
    strict: bool = False,
    relationship_names: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """
    Read loaded ORM attributes without triggering lazy database queries.
    """

    try:
        state = sa_inspect(subject=orm_obj)
        if not state:
            return {}
        result = dict(state.dict)
        if relationship_names == ():
            return result
        relationships = (
            state.mapper.relationships.keys()
            if relationship_names is None
            else relationship_names
        )
        for relationship_name in relationships:
            if (
                relationship_name in result
                or relationship_name in state.unloaded
            ):
                continue
            try:
                result[relationship_name] = getattr(orm_obj, relationship_name)
            except Exception as exc:
                if strict:
                    raise ConversionError(
                        message=f"Cannot read loaded relationship "
                        f"{type(orm_obj).__name__}.{relationship_name}: {exc}"
                    ) from exc
                logger.debug(
                    f"Cannot read relationship {relationship_name}: {exc}"
                )
        return result
    except Exception as exc:
        if strict:
            if isinstance(exc, ConversionError):
                raise
            raise ConversionError(
                message=f"Cannot inspect ORM object: {exc}"
            ) from exc
        logger.error(
            f"Cannot inspect ORM object {type(orm_obj).__name__}: {exc}"
        )
        return {}


def _get_dependency_mappings(strawberry_type: type[Any]) -> dict[str, str]:
    """
    Map declared dependencies to their private backing fields.
    """

    for cls in strawberry_type.__mro__:
        mappings = getattr(cls, "_dependency_mappings", None)
        if mappings is not None:
            return cast(dict[str, str], mappings)

    return {}


@dataclass(
    frozen=True,
    slots=True,
)
class _DirectDependency:
    """
    A resolver dependency on a column of the current model.
    """

    private_name: str
    attribute_key: str


@dataclass(
    frozen=True,
    slots=True,
)
class _RelatedDependency:
    """
    A resolver dependency on a related object's attribute.
    """

    private_name: str
    relationship_name: str
    attribute_key: str
    is_list: bool


@dataclass(
    frozen=True,
    slots=True,
)
class _ParentDependency:
    """
    A resolver dependency on an ancestor in the result tree.
    """

    private_name: str
    source_model: type[Any]
    attribute_key: str


@dataclass(
    frozen=True,
    slots=True,
)
class _CompiledFlatten:
    """
    A scalar value projected from a related model.
    """

    field_name: str
    relationship_name: str
    attribute_key: str


@dataclass(
    frozen=True,
    slots=True,
)
class _CompiledChildMapper:
    """
    Mapping rules for one child relationship.
    """

    field_name: str
    relationship_name: str
    is_list: bool
    mapper: _CompiledNodeMapper


@dataclass(
    frozen=True,
    slots=True,
)
class _CompiledNodeMapper:
    """
    Mapping rules for a single node of the selection plan.
    """

    node: SelectionNode
    all_fields: tuple[FieldBinding, ...]
    field_by_name: Mapping[str, FieldBinding]
    relationship_names: tuple[str, ...]
    scalar_fields: tuple[tuple[FieldName, AttributeKey], ...]
    direct_dependencies: tuple[_DirectDependency, ...]
    related_dependencies: tuple[_RelatedDependency, ...]
    parent_dependencies: tuple[_ParentDependency, ...]
    flatten_fields: tuple[_CompiledFlatten, ...]
    children: tuple[_CompiledChildMapper, ...]


class CompiledResultMapper:
    """
    Map SQLAlchemy results to the Strawberry types in a selection plan.
    """

    def __init__(
        self,
        plan: QueryPlan,
        registry: TypeRegistry,
    ) -> None:
        """
        Compile the mapping rules for the selected paths.
        """

        self.plan = plan
        self.registry = registry
        self.root = self._compile_nodes(nodes=(plan.root,))

    def map_result(
        self,
        result: Any,
        extra_projections: Sequence[ExtraProjectionSpec] = (),
    ) -> list[Any]:
        """
        Map a SQLAlchemy result using rows for projections and scalars
        otherwise.
        """

        if self.root.flatten_fields or extra_projections:
            return self.map_rows(
                rows=self._iterate(result=result),
                extra_projections=extra_projections,
            )

        return self.map_many(orm_objects=self._iterate(result=result.scalars()))

    def map_rows(
        self,
        rows: Iterable[Any],
        extra_projections: Sequence[ExtraProjectionSpec] = (),
    ) -> list[Any]:
        """
        Map rows that include flattened values or extra SQL projections.
        """

        return [
            self._map_row(
                row=row,
                extra_projections=extra_projections,
                row_index=row_index,
            )
            for row_index, row in enumerate(rows)
        ]

    def map_object(
        self,
        orm_obj: Any,
        *,
        row_index: int | None = None,
    ) -> Any:
        """
        Convert one loaded ORM object to its Strawberry projection.
        """

        return self._convert_node(
            compiled=self.root,
            orm_obj=orm_obj,
            ancestors=(),
            active=set(),
            projection_mapping=None,
            extra_projections=(),
            row_index=row_index,
        )

    def map_many(
        self,
        orm_objects: Iterable[Any],
    ) -> list[Any]:
        """
        Convert ORM objects in input order.
        """

        return [
            self._convert_node(
                compiled=self.root,
                orm_obj=orm_obj,
                ancestors=(),
                active=set(),
                projection_mapping=None,
                extra_projections=(),
                row_index=row_index,
            )
            for row_index, orm_obj in enumerate(orm_objects)
        ]

    def _map_row(
        self,
        row: Any,
        extra_projections: Sequence[ExtraProjectionSpec],
        row_index: int,
    ) -> Any:
        """
        Read the ORM object and projected values from a single row.
        """

        try:
            orm_obj = row[0]
            mapping = row._mapping
        except (AttributeError, IndexError, KeyError, TypeError) as exc:
            raise ConversionError(
                message=f"Missing entity or mapping in row {row_index}"
            ) from exc

        return self._convert_node(
            compiled=self.root,
            orm_obj=orm_obj,
            ancestors=(),
            active=set(),
            projection_mapping=mapping,
            extra_projections=extra_projections,
            row_index=row_index,
        )

    def _convert_node(
        self,
        compiled: _CompiledNodeMapper,
        orm_obj: Any,
        *,
        ancestors: tuple[tuple[type[Any], dict[str, Any]], ...],
        active: set[tuple[MapperIdentity, ObjectIdentity]],
        projection_mapping: Any | None,
        extra_projections: Sequence[ExtraProjectionSpec],
        row_index: int | None,
    ) -> Any:
        """
        Construct a response object from the loaded values at this path.
        """

        if orm_obj is None:
            return None
        if not isinstance(orm_obj, compiled.node.sqlalchemy_model):
            raise ConversionError(
                message=f"Expected {compiled.node.sqlalchemy_model!r} at "
                f"{'.'.join(compiled.node.response_path) or '<root>'}, "
                f"got {type(orm_obj).__name__}"
            )

        active_key = (id(compiled), id(orm_obj))
        if active_key in active:
            raise ConversionError(
                message=f"Conversion cycle detected at "
                f"{'.'.join(compiled.node.response_path) or '<root>'}"
            )

        active.add(active_key)
        try:
            loaded = _get_loaded_attributes(
                orm_obj=orm_obj,
                strict=True,
                relationship_names=compiled.relationship_names,
            )
            kwargs = {
                field_name: loaded[attribute_key]
                for field_name, attribute_key in compiled.scalar_fields
                if attribute_key in loaded
            }
            private_fields: dict[str, Any] = {}
            post_init_fields: dict[str, Any] = {}

            for direct_dependency in compiled.direct_dependencies:
                if direct_dependency.attribute_key in loaded:
                    private_fields[direct_dependency.private_name] = loaded[
                        direct_dependency.attribute_key
                    ]

            for related_dependency in compiled.related_dependencies:
                related = loaded.get(related_dependency.relationship_name)
                if related is None:
                    private_fields[related_dependency.private_name] = (
                        [] if related_dependency.is_list else None
                    )
                    continue
                related_items = (
                    related if related_dependency.is_list else (related,)
                )
                values = [
                    item_loaded[related_dependency.attribute_key]
                    for item in related_items
                    if related_dependency.attribute_key
                    in (
                        item_loaded := _get_loaded_attributes(
                            orm_obj=item,
                            strict=True,
                            relationship_names=(),
                        )
                    )
                ]
                private_fields[related_dependency.private_name] = (
                    values
                    if related_dependency.is_list
                    else (values[0] if values else None)
                )

            for parent_dependency in compiled.parent_dependencies:
                source = next(
                    (
                        values
                        for model, values in reversed(ancestors)
                        if model is parent_dependency.source_model
                    ),
                    None,
                )
                if (
                    source is not None
                    and parent_dependency.attribute_key in source
                ):
                    private_fields[parent_dependency.private_name] = source[
                        parent_dependency.attribute_key
                    ]

            child_ancestors = ancestors + (
                (compiled.node.sqlalchemy_model, loaded),
            )
            for child in compiled.children:
                related = loaded.get(child.relationship_name)
                if related is None:
                    kwargs[child.field_name] = [] if child.is_list else None
                elif child.is_list:
                    kwargs[child.field_name] = [
                        self._convert_node(
                            compiled=child.mapper,
                            orm_obj=item,
                            ancestors=child_ancestors,
                            active=active,
                            projection_mapping=None,
                            extra_projections=(),
                            row_index=row_index,
                        )
                        for item in related
                    ]
                else:
                    kwargs[child.field_name] = self._convert_node(
                        compiled=child.mapper,
                        orm_obj=related,
                        ancestors=child_ancestors,
                        active=active,
                        projection_mapping=None,
                        extra_projections=(),
                        row_index=row_index,
                    )

            for flatten in compiled.flatten_fields:
                if projection_mapping is not None:
                    kwargs[flatten.field_name] = self._projected_value(
                        mapping=projection_mapping,
                        label=flatten_label(field_name=flatten.field_name),
                        field_name=flatten.field_name,
                        row_index=row_index,
                    )
                else:
                    related = loaded.get(flatten.relationship_name)
                    related_loaded = (
                        {}
                        if related is None
                        else _get_loaded_attributes(
                            orm_obj=related,
                            strict=True,
                            relationship_names=(),
                        )
                    )
                    kwargs[flatten.field_name] = related_loaded.get(
                        flatten.attribute_key
                    )

            for extra in extra_projections:
                value = self._projected_value(
                    mapping=projection_mapping,
                    label=extra.label,
                    field_name=extra.field_name,
                    row_index=row_index,
                )
                value = extra.default if value is None else value
                binding = compiled.field_by_name.get(extra.field_name)
                if binding is None:
                    raise ConversionError(
                        message=f"Unknown field {extra.field_name!r} on "
                        f"{compiled.node.strawberry_type.__name__}"
                    )
                metadata = binding.metadata
                if metadata.is_manual_field or metadata.resolver is not None:
                    post_init_fields[extra.field_name] = value
                else:
                    kwargs[extra.field_name] = value

            self._fill_defaults(
                compiled=compiled,
                loaded=loaded,
                kwargs=kwargs,
            )
            try:
                instance = compiled.node.strawberry_type(**kwargs)
            except Exception as exc:
                location = (
                    f" at result row {row_index}"
                    if row_index is not None
                    else ""
                )
                raise ConversionError(
                    message=f"Cannot map {compiled.node.sqlalchemy_model!r} to "
                    f"{compiled.node.strawberry_type.__name__}{location}: {exc}"
                ) from exc
            for private_name, value in private_fields.items():
                object.__setattr__(instance, private_name, value)
            for field_name, value in post_init_fields.items():
                object.__setattr__(instance, field_name, value)
                object.__setattr__(instance, f"_{field_name}", value)
            return instance
        finally:
            active.remove(active_key)

    def _compile_nodes(
        self,
        nodes: tuple[SelectionNode, ...],
        ancestor_models: tuple[type[Any], ...] = (),
    ) -> _CompiledNodeMapper:
        """
        Combine mapping rules for aliases of the same relationship.
        """

        representative = nodes[0]
        if any(
            node.strawberry_type is not representative.strawberry_type
            or node.sqlalchemy_model is not representative.sqlalchemy_model
            for node in nodes[1:]
        ):
            raise ConversionError(
                message="Aliases refer to different target types"
            )

        scalar_selections = self._unique_selections(
            selection
            for node in nodes
            for selection in node.scalar_fields
        )  # fmt: skip
        manual_selections = self._unique_selections(
            selection
            for node in nodes
            for selection in node.manual_fields
        )  # fmt: skip
        flatten_selections = self._unique_selections(
            selection
            for node in nodes
            for selection in node.flatten_fields
        )  # fmt: skip
        mappings = _get_dependency_mappings(
            strawberry_type=representative.strawberry_type
        )
        direct: dict[str, _DirectDependency] = {}
        related: dict[str, _RelatedDependency] = {}
        parent: dict[str, _ParentDependency] = {}

        for selection in manual_selections:
            metadata = selection.binding.metadata
            for column_name in metadata.get_root_dependencies():
                private_name = mappings.get(
                    column_name, f"_{column_name.replace('.', '_')}"
                )
                direct[private_name] = _DirectDependency(
                    private_name,
                    self._resolve_attribute_key(
                        model=representative.sqlalchemy_model,
                        column_name=column_name,
                    ),
                )
            for (
                relationship_name,
                columns,
            ) in metadata.get_related_dependencies().items():
                relationship = getattr(
                    representative.sqlalchemy_model, relationship_name
                )
                target_model = relationship.property.mapper.class_
                for column_name in columns:
                    dependency_name = f"{relationship_name}.{column_name}"
                    private_name = mappings.get(
                        dependency_name,
                        f"_{dependency_name.replace('.', '_')}",
                    )
                    related[private_name] = _RelatedDependency(
                        private_name,
                        relationship_name,
                        self._resolve_attribute_key(
                            model=target_model,
                            column_name=column_name,
                        ),
                        bool(relationship.property.uselist),
                    )
            for dependency in metadata.parent_depends_on:
                if dependency.model not in ancestor_models:
                    raise ConversionError(
                        message=f"Field {selection.name} "
                        f"depends on parent {dependency.model.__name__}, "
                        "which is not present in its query path"
                    )
                for column_name in dependency.columns:
                    private_name = f"_{dependency.prefix}_{column_name}"
                    parent[private_name] = _ParentDependency(
                        private_name,
                        dependency.model,
                        self._resolve_attribute_key(
                            model=dependency.model,
                            column_name=column_name,
                        ),
                    )

        child_groups: dict[str, list[SelectionNode]] = {}
        for node in nodes:
            for child in node.children:
                if child.relationship is not None:
                    child_groups.setdefault(child.relationship.name, []).append(
                        child
                    )

        children: list[_CompiledChildMapper] = []
        for field_name, child_nodes in child_groups.items():
            child = child_nodes[0]
            relationship = cast(FieldSelection, child.relationship)
            relationship_name = (
                relationship.binding.metadata.relationship_attr
                or relationship.name
            )
            children.append(
                _CompiledChildMapper(
                    field_name,
                    relationship_name,
                    bool(child.is_list),
                    self._compile_nodes(
                        nodes=tuple(child_nodes),
                        ancestor_models=ancestor_models
                        + (representative.sqlalchemy_model,),
                    ),
                )
            )

        all_fields = self.registry.get_binding(
            strawberry_type=representative.strawberry_type
        ).fields
        flatten_fields = tuple(
            _CompiledFlatten(
                selection.name,
                cast(str, selection.binding.metadata.relationship_attr),
                self._resolve_attribute_key(
                    model=cast(
                        type[Any], selection.binding.target_sqlalchemy_model
                    ),
                    column_name=cast(
                        str, selection.binding.metadata.flatten_column
                    ),
                ),
            )
            for selection in flatten_selections
        )
        relationship_names = tuple(
            dict.fromkeys(
                (
                    *(
                        item.relationship_name
                        for item in related.values()
                    ),
                    *(
                        child.relationship_name
                        for child in children
                    ),
                    *(
                        flatten.relationship_name
                        for flatten in flatten_fields
                    ),
                )
            )
        )  # fmt: skip

        return _CompiledNodeMapper(
            node=representative,
            all_fields=all_fields,
            field_by_name=MappingProxyType(
                {
                    binding.name: binding
                    for binding in all_fields
                }
            ),
            relationship_names=relationship_names,
            scalar_fields=tuple(
                (
                    selection.name,
                    cast(str, selection.binding.sqlalchemy_attribute.key),
                )
                for selection in scalar_selections
            ),
            direct_dependencies=tuple(direct.values()),
            related_dependencies=tuple(related.values()),
            parent_dependencies=tuple(parent.values()),
            flatten_fields=flatten_fields,
            children=tuple(children),
        )  # fmt: skip

    @staticmethod
    def _unique_selections(
        selections: Iterable[FieldSelection],
    ) -> tuple[FieldSelection, ...]:
        """
        Remove duplicate field selections while preserving their order.
        """

        unique: dict[str, FieldSelection] = {}
        for selection in selections:
            unique.setdefault(selection.name, selection)

        return tuple(unique.values())

    @staticmethod
    def _resolve_attribute_key(
        model: type[Any],
        column_name: str,
    ) -> str:
        """
        Resolve a database column name to its mapped attribute key.
        """

        attribute = getattr(model, column_name, None)
        key = getattr(attribute, "key", None)
        if isinstance(key, str) and hasattr(
            getattr(attribute, "property", None), "columns"
        ):
            return key

        mapper = sa_inspect(subject=model)
        for column_property in mapper.column_attrs:
            if any(
                column.name == column_name or column.key == column_name
                for column in column_property.columns
            ):
                return cast(str, column_property.key)

        raise ConversionError(
            message=f"Column {model.__name__}.{column_name} is not mapped"
        )

    @staticmethod
    def _fill_defaults(
        compiled: _CompiledNodeMapper,
        loaded: dict[str, Any],
        kwargs: dict[str, Any],
    ) -> None:
        """
        Supply default values for missing constructor arguments.
        """

        for binding in compiled.all_fields:
            metadata = binding.metadata
            if binding.name in kwargs or metadata.is_manual_field:
                continue
            if metadata.is_relationship or metadata.is_flatten:
                kwargs[binding.name] = [] if metadata.is_list else None
            elif metadata.is_scalar:
                key = cast(
                    str,
                    getattr(
                        binding.sqlalchemy_attribute,
                        "key",
                        metadata.sqlalchemy_column,
                    ),
                )
                kwargs[binding.name] = loaded.get(key)

    @staticmethod
    def _projected_value(
        mapping: Any,
        label: str,
        field_name: str,
        row_index: int | None,
    ) -> Any:
        """
        Read a projected value by its SQL label.
        """

        try:
            return mapping[label]
        except (KeyError, TypeError) as exc:
            location = (
                f" at result row {row_index}" if row_index is not None else ""
            )
            raise ConversionError(
                message=f"Projected SQL label {label!r} for field "
                f"{field_name!r} is missing{location}"
            ) from exc

    @staticmethod
    def _iterate(result: Any) -> Iterator[Any]:
        """
        Return an iterator over the result rows.
        """

        try:
            return cast(Iterator[Any], iter(result))
        except TypeError:
            return cast(Iterator[Any], iter(result.all()))
