"""Path-aware GraphQL selection planning with bounded caching."""

from __future__ import annotations

import hashlib

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from threading import RLock
from typing import Any, TypeVar, Union, cast, get_args, get_origin
from weakref import WeakKeyDictionary, ref

from strawberry.types import Info

from .cache import CacheStats, PlanCache, PlanCacheKey
from .exceptions import (
    ConfigurationError,
    GraphQLMappingError,
    QueryLimitError,
    RecursionDepthError,
)
from .logger import get_logger
from .registry import TypeRegistry, registry
from .types import (
    DEFAULT_QUERY_LIMITS,
    DirectiveName,
    FieldBinding,
    FieldPath,
    FieldSelection,
    NormalizedArguments,
    PlanCost,
    ProjectionCount,
    QueryLimits,
    QueryPlan,
    RelationshipCount,
    SelectionNode,
    TypeBinding,
)


logger = get_logger(__name__)

T = TypeVar("T")
MAX_RECURSION_DEPTH = DEFAULT_QUERY_LIMITS.max_depth
MAX_CACHE_SIZE = 1000


@dataclass(
    frozen=True,
    slots=True,
)
class _MergedField:
    """
    Selections that share a GraphQL response name.
    """

    name: str
    response_name: str
    arguments: NormalizedArguments
    selections: tuple[Any, ...]


@dataclass(
    frozen=True,
    slots=True,
)
class _RawCost:
    """
    Selection size and depth measured before planning.
    """

    max_depth: int
    max_syntax_depth: int
    nodes: int


class SelectionPlanner:
    """
    Compile Strawberry selections into immutable plans for loading ORM data.
    """

    def __init__(
        self,
        type_registry: TypeRegistry = registry,
        *,
        limits: QueryLimits = DEFAULT_QUERY_LIMITS,
        cache_size: int = MAX_CACHE_SIZE,
        cache: PlanCache | None = None,
    ) -> None:
        """
        Configure the type registry, selection limits and plan cache.
        """

        self.registry = type_registry
        self.limits = limits
        self.cache = (
            cache if cache is not None else PlanCache(max_size=cache_size)
        )

    def plan(
        self,
        info: Info[Any, Any] | Any,
        root_type: type[T],
        pagination_items_field: str = "items",
        *,
        limits: QueryLimits | None = None,
        use_cache: bool = True,
    ) -> QueryPlan:
        """
        Validate the selection and return a plan for the requested fields.

        Depth and node limits apply before cache lookup. Set use_cache=False to
        build a fresh plan without reading or updating the cache.
        """

        active_limits = limits or self.limits
        root_fields = self._root_selections(info=info)
        planned_root_type = self._resolve_planned_type(
            root_type=root_type,
            fields=root_fields,
        )
        root_binding = self.registry.get_binding(
            strawberry_type=planned_root_type
        )
        registry_revision = self.registry.revision
        schema = getattr(info, "schema", None)
        converter = getattr(
            getattr(schema, "config", None), "name_converter", None
        )
        root_map = _field_map(
            binding=root_binding,
            converter=converter,
        )
        raw_cost = self._validate_raw_budgets(
            fields=root_fields,
            pagination_items_field=pagination_items_field,
            limits=active_limits,
            root_field_names=frozenset(root_map),
        )
        fingerprint = self._fingerprint(
            fields=root_fields,
            recursive=raw_cost.max_syntax_depth <= 100,
        )

        cache_key = PlanCacheKey(
            fingerprint=fingerprint,
            registry_identity=self.registry._cache_identity,
            schema_identity=ref(schema) if converter is not None else None,
            root_type=cast(object, root_type),
            registry_revision=registry_revision,
            limits=active_limits,
            pagination_items_field=pagination_items_field,
        )
        if use_cache:
            cached = self.cache.get(cache_key)
            if cached is not None:
                self._ensure_registry_revision(expected=registry_revision)
                self._check_limit(
                    limit_name="max_relationships",
                    actual=cached.cost.relationships,
                    limit=active_limits.max_relationships,
                )
                self._check_limit(
                    limit_name="max_projections",
                    actual=cached.cost.projections,
                    limit=active_limits.max_projections,
                )
                return cached

        root_node = self._build_node(
            fields=root_fields,
            type_binding=root_binding,
            converter=converter,
            field_map=root_map,
            schema_path=(),
            response_path=(),
            orm_path=(),
            relationship=None,
            pagination_items_field=pagination_items_field,
            is_root=True,
        )
        diagnostics = self._collect_diagnostics(root=root_node)
        relationships, projections = self._measure_plan_cost(root=root_node)
        self._ensure_registry_revision(expected=registry_revision)
        self._check_limit(
            limit_name="max_relationships",
            actual=relationships,
            limit=active_limits.max_relationships,
        )
        self._check_limit(
            limit_name="max_projections",
            actual=projections,
            limit=active_limits.max_projections,
        )
        result = QueryPlan(
            root=root_node,
            fingerprint=fingerprint,
            cost=PlanCost(
                max_depth=raw_cost.max_depth,
                nodes=raw_cost.nodes,
                relationships=relationships,
                projections=projections,
            ),
            registry_revision=registry_revision,
            limits=active_limits,
            pagination_items_field=pagination_items_field,
            diagnostics=diagnostics,
        )
        if use_cache:
            self.cache.set(cache_key, result)

        return result

    @staticmethod
    def _root_selections(info: Info[Any, Any] | Any) -> tuple[Any, ...]:
        """
        Combine the selections of all root fields in the resolver context.
        """

        selected_fields = getattr(info, "selected_fields", ())
        if not selected_fields:
            return ()

        return tuple(
            selection
            for root in selected_fields
            for selection in tuple(getattr(root, "selections", ()) or ())
        )

    def _resolve_planned_type(
        self,
        root_type: type[T],
        fields: Sequence[Any],
    ) -> type[Any]:
        """
        Resolve a concrete root projection from the type and fragment
        conditions.
        """

        if (
            self.registry.get_sqlalchemy_model(strawberry_type=root_type)
            is not None
        ):
            return root_type

        candidates = self._union_types(root_type=root_type)
        registered = tuple(
            candidate
            for candidate in candidates
            if self.registry.get_sqlalchemy_model(strawberry_type=candidate)
            is not None
        )
        if not registered:
            raise GraphQLMappingError(f"Type {root_type!r} is not registered")

        conditions = {
            condition
            for field in fields
            if (condition := _type_condition_name(field=field)) is not None
        }
        matching = tuple(
            candidate
            for candidate in registered
            if conditions.intersection(
                _strawberry_type_names(strawberry_type=candidate)
            )
        )
        if len(matching) == 1:
            return matching[0]
        if len(registered) == 1:
            return registered[0]

        raise ConfigurationError(
            f"Union {root_type!r} does not identify a single result type"
        )

    @staticmethod
    def _union_types(root_type: type[Any]) -> tuple[type[Any], ...]:
        """
        Return the possible members of a union type.
        """

        union_types = getattr(root_type, "__union_types__", None)
        if union_types:
            return cast(tuple[type[Any], ...], tuple(union_types))
        if get_origin(root_type) is Union or get_args(root_type):
            return cast(
                tuple[type[Any], ...],
                tuple(
                    value
                    for value in get_args(root_type)
                    if value is not type(None)
                ),
            )

        return ()

    def _validate_raw_budgets(
        self,
        fields: Sequence[Any],
        pagination_items_field: str,
        limits: QueryLimits,
        *,
        root_field_names: frozenset[str],
    ) -> _RawCost:
        """
        Check depth and node limits before consulting the plan cache.
        """

        max_depth = 0
        max_syntax_depth = 0
        nodes = 0
        stack = [
            (field, 1, 1, True)
            for field in reversed(fields)
        ]  # fmt: skip
        while stack:
            field, depth, syntax_depth, is_root = stack.pop()
            children = tuple(getattr(field, "selections", ()) or ())
            nodes += 1
            max_syntax_depth = max(max_syntax_depth, syntax_depth)
            self._check_limit(
                limit_name="max_nodes",
                actual=nodes,
                limit=limits.max_nodes,
            )
            if _type_condition_name(field=field) is not None:
                stack.extend(
                    (child, depth, syntax_depth + 1, is_root)
                    for child in reversed(children)
                )
                continue

            name = _field_name(field=field)
            if name is None or name.startswith("__"):
                continue
            if (
                is_root
                and name == pagination_items_field
                and name not in root_field_names
            ):
                stack.extend(
                    (child, depth, syntax_depth + 1, True)
                    for child in reversed(children)
                )
                continue

            max_depth = max(max_depth, depth)
            if depth > limits.max_depth:
                raise RecursionDepthError(
                    message=f"Max depth exceeded at {name!r}",
                    max_depth=limits.max_depth,
                )
            stack.extend(
                (child, depth + 1, syntax_depth + 1, False)
                for child in reversed(children)
            )

        return _RawCost(
            max_depth=max_depth,
            max_syntax_depth=max_syntax_depth,
            nodes=nodes,
        )

    def _build_node(
        self,
        *,
        fields: Sequence[Any],
        type_binding: TypeBinding,
        converter: Any,
        field_map: Mapping[str, FieldBinding],
        schema_path: FieldPath,
        response_path: FieldPath,
        orm_path: FieldPath,
        relationship: FieldSelection | None,
        pagination_items_field: str,
        is_root: bool,
    ) -> SelectionNode:
        """
        Build a plan node for one path and its descendants.
        """

        scalar_fields: list[FieldSelection] = []
        manual_fields: list[FieldSelection] = []
        flatten_fields: list[FieldSelection] = []
        children: list[SelectionNode] = []
        missing: list[str] = []

        for field in self._merged_fields(
            fields=fields,
            strawberry_type=type_binding.strawberry_type,
            field_map=field_map,
            pagination_items_field=pagination_items_field,
            is_root=is_root,
        ):
            field_schema_path = schema_path + (field.name,)
            field_response_path = response_path + (field.response_name,)
            binding = field_map.get(field.name)
            if binding is None:
                missing.append(".".join(field_schema_path))
                continue
            selection = FieldSelection(
                name=binding.name,
                response_name=field.response_name,
                schema_path=field_schema_path,
                response_path=field_response_path,
                binding=binding,
            )
            metadata = binding.metadata
            if metadata.is_manual_field:
                manual_fields.append(selection)
            elif metadata.is_flatten:
                flatten_fields.append(selection)
            elif metadata.is_relationship:
                target_type = binding.target_strawberry_type
                target_model = binding.target_sqlalchemy_model
                if target_type is None or target_model is None:
                    raise GraphQLMappingError(
                        f"Missing target for relationship {field.name!r}"
                    )
                relationship_attr = metadata.relationship_attr or binding.name
                child_binding = self.registry.get_binding(
                    strawberry_type=target_type
                )
                children.append(
                    self._build_node(
                        fields=field.selections,
                        type_binding=child_binding,
                        converter=converter,
                        field_map=_field_map(
                            binding=child_binding,
                            converter=converter,
                        ),
                        schema_path=field_schema_path,
                        response_path=field_response_path,
                        orm_path=orm_path + (relationship_attr,),
                        relationship=selection,
                        pagination_items_field=pagination_items_field,
                        is_root=False,
                    )
                )
            elif metadata.sqlalchemy_column is not None:
                scalar_fields.append(selection)
            else:
                missing.append(".".join(field_schema_path))

        return SelectionNode(
            schema_path=schema_path,
            response_path=response_path,
            orm_path=orm_path,
            strawberry_type=type_binding.strawberry_type,
            sqlalchemy_model=type_binding.sqlalchemy_model,
            relationship=relationship,
            is_list=relationship.binding.relationship_uselist
            if relationship is not None
            else None,
            scalar_fields=tuple(scalar_fields),
            manual_fields=tuple(manual_fields),
            flatten_fields=tuple(flatten_fields),
            children=tuple(children),
            missing_fields=tuple(missing),
        )

    def _merged_fields(
        self,
        fields: Sequence[Any],
        strawberry_type: type[Any],
        field_map: Mapping[str, FieldBinding],
        pagination_items_field: str,
        *,
        is_root: bool,
    ) -> tuple[_MergedField, ...]:
        """
        Merge compatible selections that share a response name.
        """

        effective = self._effective_fields(
            fields=fields,
            strawberry_type=strawberry_type,
            field_map=field_map,
            pagination_items_field=pagination_items_field,
            is_root=is_root,
        )
        merged: dict[str, _MergedField] = {}
        for field in effective:
            name = _field_name(field=field)
            if name is None or name.startswith("__"):
                continue
            response_name = _field_alias(field=field) or name
            arguments = _field_arguments(field=field)
            existing = merged.get(response_name)
            selections = tuple(getattr(field, "selections", ()) or ())
            if existing is None:
                merged[response_name] = _MergedField(
                    name, response_name, arguments, selections
                )
                continue
            if existing.name != name or existing.arguments != arguments:
                raise GraphQLMappingError(
                    f"Conflicting GraphQL selections for {response_name!r}"
                )
            merged[response_name] = replace(
                existing, selections=existing.selections + selections
            )

        return tuple(merged.values())

    def _effective_fields(
        self,
        fields: Sequence[Any],
        strawberry_type: type[Any],
        field_map: Mapping[str, FieldBinding],
        pagination_items_field: str,
        *,
        is_root: bool,
    ) -> tuple[Any, ...]:
        """
        Expand fragments that match the type and pass the directive checks.
        """

        result: list[Any] = []
        stack = list(reversed(fields))
        while stack:
            field = stack.pop()
            if not _field_is_included(field=field):
                continue
            children = tuple(getattr(field, "selections", ()) or ())
            type_condition = _type_condition_name(field=field)
            if type_condition is not None:
                if type_condition in _strawberry_type_names(
                    strawberry_type=strawberry_type
                ):
                    stack.extend(reversed(children))
                continue

            name = _field_name(field=field)
            if (
                is_root
                and name == pagination_items_field
                and name not in field_map
            ):
                stack.extend(reversed(children))
                continue
            result.append(field)

        return tuple(result)

    @staticmethod
    def _fingerprint(
        fields: Sequence[Any],
        *,
        recursive: bool,
    ) -> str:
        """
        Compute a stable fingerprint for the selection tree.
        """

        serializer = (
            _serialize_field_recursive if recursive else _serialize_field
        )
        serialized = sorted(
            serializer(field)
            for field in fields
        )  # fmt: skip

        return hashlib.sha256("|".join(serialized).encode()).hexdigest()

    @staticmethod
    def _measure_plan_cost(
        root: SelectionNode,
    ) -> tuple[RelationshipCount, ProjectionCount]:
        """
        Count distinct relationship paths and projected values.
        """

        relationship_paths: set[FieldPath] = set()
        projections = 0
        stack = [root]
        while stack:
            node = stack.pop()
            relationship_paths.update(
                child.orm_path
                for child in node.children
            )  # fmt: skip
            projections += len(node.scalar_fields) + len(node.flatten_fields)
            for selection in node.flatten_fields:
                relationship_attr = selection.binding.metadata.relationship_attr
                if relationship_attr is not None:
                    relationship_paths.add(node.orm_path + (relationship_attr,))
            for selection in node.manual_fields:
                metadata = selection.binding.metadata
                projections += len(metadata.get_root_dependencies())
                related_dependencies = metadata.get_related_dependencies()
                projections += sum(
                    len(columns)
                    for columns in related_dependencies.values()
                )  # fmt: skip
                relationship_paths.update(
                    node.orm_path + (relationship,)
                    for relationship in related_dependencies
                )
                projections += sum(
                    len(dependency.columns)
                    for dependency in metadata.parent_depends_on
                )
            stack.extend(node.children)

        return len(relationship_paths), projections

    @staticmethod
    def _collect_diagnostics(root: SelectionNode) -> tuple[str, ...]:
        """
        Collect diagnostics for selected fields without a mapping.
        """

        diagnostics: list[str] = []
        stack = [root]
        while stack:
            node = stack.pop()
            diagnostics.extend(
                f"Unmapped field: {field}"
                for field in node.missing_fields
            )  # fmt: skip
            stack.extend(reversed(node.children))

        return tuple(diagnostics)

    @staticmethod
    def _check_limit(
        limit_name: str,
        actual: int,
        limit: int,
    ) -> None:
        """
        Raise a query limit error when the measured cost exceeds the budget.
        """

        if actual > limit:
            raise QueryLimitError(
                message=f"{limit_name} exceeded: {actual} > {limit}",
                limit_name=limit_name,
                limit=limit,
                actual=actual,
            )

    def _ensure_registry_revision(
        self,
        expected: int,
    ) -> None:
        """
        Detect registry changes made while the plan was being built.
        """

        actual = self.registry.revision
        if actual != expected:
            raise ConfigurationError(
                f"Registry changed during query planning: {expected}→{actual}"
            )


def _field_map(
    binding: TypeBinding,
    converter: Any,
) -> dict[str, FieldBinding]:
    """
    Map field names from the active GraphQL schema to their bindings.
    """

    by_name = {
        field.name: field
        for field in binding.fields
    }  # fmt: skip
    if converter is None:
        return by_name

    definition = getattr(
        binding.strawberry_type, "__strawberry_definition__", None
    )

    return {
        converter.from_field(field): by_name[field.python_name]
        for field in getattr(definition, "fields", ())
        if field.python_name in by_name
    }


# A cache must never retain the registry used as its own weak key.
_default_caches: WeakKeyDictionary[TypeRegistry, PlanCache] = (
    WeakKeyDictionary()
)
_default_planners_lock = RLock()


def _default_planner(type_registry: TypeRegistry) -> SelectionPlanner:
    """
    Return a planner that shares the registry's default plan cache.
    """

    with _default_planners_lock:
        cache = _default_caches.get(type_registry)
        if cache is None:
            cache = PlanCache(max_size=MAX_CACHE_SIZE)
            _default_caches[type_registry] = cache
        return SelectionPlanner(
            type_registry=type_registry,
            cache=cache,
        )


def analyze_query_plan[T](
    info: Info[Any, Any] | Any,
    root_type: type[T],
    pagination_items_field: str = "items",
    *,
    limits: QueryLimits = DEFAULT_QUERY_LIMITS,
    use_cache: bool = True,
    type_registry: TypeRegistry = registry,
) -> QueryPlan:
    """
    Build a query plan for the fields selected by the client.
    """

    return _default_planner(type_registry=type_registry).plan(
        info=info,
        root_type=root_type,
        pagination_items_field=pagination_items_field,
        limits=limits,
        use_cache=use_cache,
    )


def clear_analysis_cache(type_registry: TypeRegistry | None = None) -> None:
    """
    Clear the default plan cache for one registry or for all registries.
    """

    with _default_planners_lock:
        if type_registry is not None:
            cache = _default_caches.get(type_registry)
            if cache is not None:
                cache.clear()
            return
        for cache in tuple(_default_caches.values()):
            cache.clear()

    logger.info("Analysis caches cleared")


def get_analysis_cache_stats(
    type_registry: TypeRegistry = registry,
) -> CacheStats:
    """
    Return a snapshot of the plan cache counters.
    """

    return _default_planner(type_registry=type_registry).cache.stats()


def serialize_field_for_hash(field: Any) -> str:
    """
    Serialize a field and its descendants for plan comparison.
    """

    return _serialize_field(field=field)


def _serialize_field(field: Any) -> str:
    """
    Serialize a deep selection tree using an explicit stack.
    """

    serialized: dict[int, str] = {}
    stack = [(field, False)]
    while stack:
        current, expanded = stack.pop()
        children = tuple(getattr(current, "selections", ()) or ())
        if not expanded:
            stack.append((current, True))
            stack.extend(
                (child, False)
                for child in reversed(children)
            )  # fmt: skip
            continue
        name = _field_name(field=current) or ""
        alias = _field_alias(field=current) or ""
        condition = _type_condition_name(field=current) or ""
        arguments = _field_arguments(field=current)
        directives = _field_directives(field=current)
        child_values = tuple(
            sorted(
                serialized[id(child)]
                for child in children
            )
        )  # fmt: skip
        payload = repr(
            (name, alias, condition, arguments, directives, child_values)
        )
        serialized[id(current)] = hashlib.sha256(payload.encode()).hexdigest()

    return serialized[id(field)]


def _serialize_field_recursive(field: Any) -> str:
    """
    Recursively serialize a shallow selection tree.
    """

    children = tuple(getattr(field, "selections", ()) or ())
    child_values = tuple(
        sorted(
            _serialize_field_recursive(field=child)
            for child in children
        )
    )  # fmt: skip
    payload = repr(
        (
            _field_name(field=field) or "",
            _field_alias(field=field) or "",
            _type_condition_name(field=field) or "",
            _field_arguments(field=field),
            _field_directives(field=field),
            child_values,
        )
    )

    return hashlib.sha256(payload.encode()).hexdigest()


def _field_name(field: Any) -> str | None:
    """
    Read the schema name of a selected field.
    """

    return _text_value(value=getattr(field, "name", None))


def _field_alias(field: Any) -> str | None:
    """
    Read the alias used in the response, if present.
    """

    return _text_value(value=getattr(field, "alias", None))


def _type_condition_name(field: Any) -> str | None:
    """
    Return the type condition of a fragment, if present.
    """

    condition = getattr(field, "type_condition", None)
    if condition is None:
        return None

    return _text_value(value=getattr(condition, "name", condition))


def _field_arguments(field: Any) -> NormalizedArguments:
    """
    Normalize the arguments of a selected field.
    """

    return _normalized_arguments(arguments=getattr(field, "arguments", None))


def _field_directives(
    field: Any,
) -> tuple[tuple[DirectiveName, NormalizedArguments], ...]:
    """
    Sort directives and normalize their argument values.
    """

    directives = getattr(field, "directives", ()) or ()
    if isinstance(directives, Mapping):
        return tuple(
            sorted(
                (name, _normalized_arguments(arguments=args))
                for name, args in directives.items()
            )
        )

    return tuple(
        sorted(
            (
                _text_value(value=getattr(directive, "name", None))
                or type(directive).__name__,
                _normalized_arguments(
                    arguments=getattr(directive, "arguments", None)
                ),
            )
            for directive in directives
        )
    )


def _field_is_included(field: Any) -> bool:
    """
    Evaluate the skip and include directives for this selection.
    """

    directives = getattr(field, "directives", ()) or ()
    if not directives:
        return True

    pairs = (
        directives.items()
        if isinstance(directives, Mapping)
        else (
            (
                _text_value(value=getattr(d, "name", None)),
                getattr(d, "arguments", None),
            )
            for d in directives
        )
    )
    for name, arguments in pairs:
        if not isinstance(arguments, Mapping):
            continue
        condition = arguments.get("if")
        nested = getattr(condition, "value", None)
        if nested is not None:
            condition = nested
        if name == "skip" and condition is True:
            return False
        if name == "include" and condition is False:
            return False

    return True


def _normalized_arguments(arguments: Any) -> NormalizedArguments:
    """
    Represent arguments in a stable order for comparison.
    """

    if not isinstance(arguments, Mapping):
        return ()

    return tuple(
        sorted(
            (str(key), repr(value))
            for key, value in arguments.items()
        )
    )  # fmt: skip


def _text_value(value: Any) -> str | None:
    """
    Extract text from a value, a node or a callable.
    """

    if callable(value):
        value = value()

    nested = getattr(value, "value", None)
    if nested is not None:
        value = nested

    return value if isinstance(value, str) else None


def _strawberry_type_name(strawberry_type: Any) -> str:
    """
    Return the type name from its Strawberry definition.
    """

    definition = getattr(strawberry_type, "__strawberry_definition__", None)
    name = getattr(definition, "name", None)
    if isinstance(name, str):
        return name

    direct_name = getattr(strawberry_type, "name", None)
    if isinstance(direct_name, str):
        return direct_name

    python_name = getattr(strawberry_type, "__name__", None)

    return python_name if isinstance(python_name, str) else str(strawberry_type)


def _strawberry_type_names(strawberry_type: type[Any]) -> frozenset[str]:
    """
    Collect the names of the type and its implemented interfaces.
    """

    names = {
        _strawberry_type_name(strawberry_type=base)
        for base in strawberry_type.__mro__
        if base is not object
    }
    definition = getattr(strawberry_type, "__strawberry_definition__", None)
    interfaces = getattr(definition, "interfaces", ()) or ()
    names.update(
        _strawberry_type_name(strawberry_type=interface)
        for interface in interfaces
    )

    return frozenset(names)
