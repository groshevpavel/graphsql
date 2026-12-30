from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace
from typing import Annotated, Any, cast

import pytest
import strawberry

from sqlalchemy import ForeignKey, Integer, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from graphsql import (
    ConfigurationError,
    QueryLimitError,
    QueryLimits,
    SelectionPlanner,
    TypeRegistry,
    auto_resolve,
    depends_on,
    join,
)
from graphsql.analyzers import (
    analyze_query_plan,
    clear_analysis_cache,
    get_analysis_cache_stats,
    serialize_field_for_hash,
)
from graphsql.cache import BoundedLRU, PlanCache
from graphsql.exceptions import RecursionDepthError


class Base(DeclarativeBase):
    """
    Base class for the SQLAlchemy test models.
    """

    pass


class PlannerParent(Base):
    """
    A root model for testing selection plans.
    """

    __tablename__ = "test_graphsql_planner_parent"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(length=32))
    children: Mapped[list[PlannerChild]] = relationship(back_populates="parent")


class PlannerChild(Base):
    """
    A related model for testing nested selections.
    """

    __tablename__ = "test_graphsql_planner_child"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    parent_id: Mapped[int] = mapped_column(
        ForeignKey(column="test_graphsql_planner_parent.id")
    )
    value: Mapped[str] = mapped_column(String(length=32))
    parent: Mapped[PlannerParent] = relationship(back_populates="children")


planner_registry = TypeRegistry()


@auto_resolve(
    sqlalchemy_model=PlannerChild,
    type_registry=planner_registry,
)
@strawberry.type
class PlannerChildType:
    """
    The child projection used in nested selections.
    """

    id: int
    value: str


@auto_resolve(
    sqlalchemy_model=PlannerParent,
    type_registry=planner_registry,
)
@strawberry.type
class PlannerParentType:
    """
    A parent projection with a selectable relationship.
    """

    id: int
    name: str
    children: Annotated[
        list[PlannerChildType],
        join(
            table_name="test_graphsql_planner_child",
            relationship_attr="children",
        ),
    ]


@strawberry.type
class AdditionalProjection:
    """
    An additional type for testing registry revisions.
    """

    id: int


@auto_resolve(
    sqlalchemy_model=PlannerParent,
    type_registry=planner_registry,
)
@strawberry.type
class PlannerDependencyType:
    """
    A projection with a dependency on a related column.
    """

    id: int

    @strawberry.field
    @depends_on("children.value")
    def child_values(self) -> str:
        """
        Join the values loaded for all children.
        """

        return ""


@dataclass
class FieldNode:
    """
    One field in a test selection tree.
    """

    name: str | None
    selections: list[FieldNode]
    alias: str | None = None
    type_condition: object | None = None
    arguments: dict[str, Any] | None = None
    directives: list[object] | None = None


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


def _limits(**overrides: int) -> QueryLimits:
    """
    Build the query limits for a planner test.
    """

    values = {
        "max_depth": 10,
        "max_nodes": 100,
        "max_relationships": 20,
        "max_projections": 100,
        "max_page_size": 1000,
    }
    values.update(overrides)
    return QueryLimits(**values)


def test_plan_preserves_alias_and_relationship_paths() -> None:
    """
    Preserve both the response alias and the ORM relationship path.
    """

    fragment = FieldNode(
        name=None,
        selections=[
            FieldNode(
                name="name",
                selections=[],
                alias="displayName",
            ),
            FieldNode(
                name="children",
                selections=[
                    FieldNode(
                        name="id",
                        selections=[],
                        alias="childId",
                    )
                ],
                alias="kids",
            ),
        ],
        type_condition=SimpleNamespace(name="PlannerParentType"),
    )

    plan = SelectionPlanner(type_registry=planner_registry).plan(
        info=_info(fragment),
        root_type=PlannerParentType,
    )

    assert plan.root.schema_path == ()
    assert plan.root.response_path == ()
    assert plan.root.orm_path == ()
    assert [
        (
            field.name,
            field.response_name,
            field.schema_path,
            field.response_path,
        )
        for field in plan.root.scalar_fields
    ] == [("name", "displayName", ("name",), ("displayName",))]

    child = plan.root.children[0]
    assert child.schema_path == ("children",)
    assert child.response_path == ("kids",)
    assert child.orm_path == ("children",)
    assert child.strawberry_type is PlannerChildType
    assert child.sqlalchemy_model is PlannerChild
    assert child.relationship is not None
    assert child.relationship.name == "children"
    assert [
        (field.name, field.response_name)
        for field in child.scalar_fields
    ] == [("id", "childId")]  # fmt: skip
    assert plan.cost.max_depth == 2
    assert plan.cost.relationships == 1
    assert plan.cost.projections == 2


def test_selection_planner_merges_all_root_selected_fields() -> None:
    """
    Combine selections from every occurrence of the root field.
    """

    info = SimpleNamespace(
        selected_fields=[
            FieldNode(
                name="root",
                selections=[
                    FieldNode(
                        name="id",
                        selections=[],
                    )
                ],
            ),
            FieldNode(
                name="root",
                selections=[
                    FieldNode(
                        name="name",
                        selections=[],
                    )
                ],
            ),
        ]
    )

    plan = SelectionPlanner(type_registry=planner_registry).plan(
        info=info,
        root_type=PlannerParentType,
    )

    assert [
        field.name
        for field in plan.root.scalar_fields
    ] == ["id", "name"]  # fmt: skip


def test_selection_planner_applies_skip_include_and_keys_directives() -> None:
    """
    Evaluate conditional directives and include their values in the cache key.
    """

    skipped = _info(
        FieldNode(
            name="id",
            selections=[],
        ),
        FieldNode(
            name="name",
            selections=[],
            directives=[
                SimpleNamespace(
                    name="include",
                    arguments={"if": False},
                )
            ],
        ),
    )
    included = _info(
        FieldNode(
            name="id",
            selections=[],
        ),
        FieldNode(
            name="name",
            selections=[],
            directives=[
                SimpleNamespace(
                    name="include",
                    arguments={"if": True},
                )
            ],
        ),
    )
    planner = SelectionPlanner(type_registry=planner_registry)

    skipped_plan = planner.plan(
        info=skipped,
        root_type=PlannerParentType,
    )
    included_plan = planner.plan(
        info=included,
        root_type=PlannerParentType,
    )

    assert [
        field.name
        for field in skipped_plan.root.scalar_fields
    ] == ["id"]  # fmt: skip
    assert [
        field.name
        for field in included_plan.root.scalar_fields
    ] == [
        "id",
        "name",
    ]  # fmt: skip
    assert skipped_plan.fingerprint != included_plan.fingerprint


def test_dotted_dependency_consumes_relationship_budget() -> None:
    """
    Count related column dependencies against the relationship budget.
    """

    info = _info(
        FieldNode(
            name="child_values",
            selections=[],
        )
    )

    with pytest.raises(QueryLimitError, match="max_relationships"):
        SelectionPlanner(
            type_registry=planner_registry,
            limits=_limits(max_relationships=0),
        ).plan(
            info=info,
            root_type=PlannerDependencyType,
        )


@pytest.mark.parametrize(
    ("limits", "info", "error"),
    [
        (
            _limits(max_depth=1),
            _info(
                FieldNode(
                    name="children",
                    selections=[
                        FieldNode(
                            name="id",
                            selections=[],
                        )
                    ],
                )
            ),
            RecursionDepthError,
        ),
        (
            _limits(max_nodes=1),
            _info(
                FieldNode(
                    name="id",
                    selections=[],
                ),
                FieldNode(
                    name="name",
                    selections=[],
                ),
            ),
            QueryLimitError,
        ),
        (
            _limits(max_relationships=0),
            _info(
                FieldNode(
                    name="children",
                    selections=[
                        FieldNode(
                            name="id",
                            selections=[],
                        )
                    ],
                )
            ),
            QueryLimitError,
        ),
        (
            _limits(max_projections=1),
            _info(
                FieldNode(
                    name="id",
                    selections=[],
                ),
                FieldNode(
                    name="name",
                    selections=[],
                ),
            ),
            QueryLimitError,
        ),
    ],
)
def test_selection_planner_enforces_all_resource_budgets(
    limits: QueryLimits,
    info: SimpleNamespace,
    error: type[Exception],
) -> None:
    """
    Enforce each selection budget independently.
    """

    with pytest.raises(error):
        SelectionPlanner(
            type_registry=planner_registry,
            limits=limits,
        ).plan(
            info=info,
            root_type=PlannerParentType,
        )


def test_selection_plan_cache_key_includes_limits_and_registry_revision() -> (
    None
):
    """
    Separate cached plans by query limits and registry revision.
    """

    local_registry = TypeRegistry()
    local_registry.register(
        strawberry_type=PlannerChildType,
        sqlalchemy_model=PlannerChild,
    )
    local_registry.register(
        strawberry_type=PlannerParentType,
        sqlalchemy_model=PlannerParent,
    )
    planner = SelectionPlanner(
        type_registry=local_registry,
        cache_size=4,
    )
    info = _info(
        FieldNode(
            name="id",
            selections=[],
        )
    )

    first = planner.plan(
        info=info,
        root_type=PlannerParentType,
        limits=_limits(max_nodes=10),
    )
    cached = planner.plan(
        info=info,
        root_type=PlannerParentType,
        limits=_limits(max_nodes=10),
    )
    different_limits = planner.plan(
        info=info,
        root_type=PlannerParentType,
        limits=_limits(max_nodes=11),
    )
    different_wrapper = planner.plan(
        info=info,
        root_type=PlannerParentType,
        pagination_items_field="records",
        limits=_limits(max_nodes=10),
    )

    assert cached is first
    assert different_limits is not first
    assert different_wrapper is not first

    local_registry.register(
        strawberry_type=AdditionalProjection,
        sqlalchemy_model=PlannerParent,
    )
    after_revision = planner.plan(
        info=info,
        root_type=PlannerParentType,
        limits=_limits(max_nodes=10),
    )

    assert after_revision is not first


def test_shared_plan_cache_isolates_registry_identity() -> None:
    """
    Keep plans from different registries distinct in a shared cache.
    """

    first_registry = TypeRegistry()
    second_registry = TypeRegistry()
    for local_registry in (first_registry, second_registry):
        local_registry.register(
            strawberry_type=PlannerChildType,
            sqlalchemy_model=PlannerChild,
        )
        local_registry.register(
            strawberry_type=PlannerParentType,
            sqlalchemy_model=PlannerParent,
        )
    shared_cache = PlanCache(max_size=4)
    info = _info(
        FieldNode(
            name="id",
            selections=[],
        )
    )

    first = SelectionPlanner(
        type_registry=first_registry,
        cache=shared_cache,
    ).plan(
        info=info,
        root_type=PlannerParentType,
    )
    second = SelectionPlanner(
        type_registry=second_registry,
        cache=shared_cache,
    ).plan(
        info=info,
        root_type=PlannerParentType,
    )

    assert second is not first
    assert shared_cache.stats().size == 2


def test_selection_planner_rejects_registry_change_during_compilation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Reject plans built while their registry changes.
    """

    local_registry = TypeRegistry()
    local_registry.register(
        strawberry_type=PlannerChildType,
        sqlalchemy_model=PlannerChild,
    )
    local_registry.register(
        strawberry_type=PlannerParentType,
        sqlalchemy_model=PlannerParent,
    )
    planner = SelectionPlanner(type_registry=local_registry)
    original_build_node = planner._build_node

    def build_and_mutate(**kwargs: Any) -> Any:
        """
        Change the registry during selection node construction.
        """

        node = original_build_node(**kwargs)
        if (
            local_registry.get_sqlalchemy_model(
                strawberry_type=AdditionalProjection
            )
            is None
        ):
            local_registry.register(
                strawberry_type=AdditionalProjection,
                sqlalchemy_model=PlannerParent,
            )
        return node

    monkeypatch.setattr(planner, "_build_node", build_and_mutate)

    with pytest.raises(
        ConfigurationError, match="changed during query planning"
    ):
        planner.plan(
            info=_info(
                FieldNode(
                    name="id",
                    selections=[],
                )
            ),
            root_type=PlannerParentType,
        )


def test_bounded_lru_evicts_only_the_least_recently_used_entry() -> None:
    """
    Evict only the least recently used entry when the cache fills.
    """

    cache: BoundedLRU[str, object] = BoundedLRU(max_size=2)
    first = object()
    second = object()
    third = object()

    cache.set("first", first)
    cache.set("second", second)
    assert cache.get("first") is first
    cache.set("third", third)

    assert cache.get("first") is first
    assert cache.get("second") is None
    assert cache.get("third") is third
    assert cache.stats().evictions == 1


def test_query_limits_reject_unsafe_recursion_configuration() -> None:
    """
    Reject depth limits that exceed the supported recursion bounds.
    """

    with pytest.raises(ValueError, match="safety ceiling"):
        QueryLimits(max_depth=101)


def test_planner_handles_empty_wrapped_and_introspection_selections() -> None:
    """
    Handle empty selections, pagination wrappers and introspection fields.
    """

    planner = SelectionPlanner(type_registry=planner_registry)

    empty = planner.plan(
        info=SimpleNamespace(selected_fields=[]),
        root_type=PlannerParentType,
    )
    wrapped = planner.plan(
        info=_info(
            FieldNode(
                name="items",
                selections=[
                    FieldNode(
                        name="id",
                        selections=[],
                    )
                ],
            )
        ),
        root_type=PlannerParentType,
    )
    introspected = planner.plan(
        info=_info(
            FieldNode(
                name="__typename",
                selections=[],
            ),
            FieldNode(
                name="id",
                selections=[],
            ),
        ),
        root_type=PlannerParentType,
    )

    assert empty.root.scalar_fields == ()
    assert [
        field.name
        for field in wrapped.root.scalar_fields
    ] == ["id"]  # fmt: skip
    assert [
        field.name
        for field in introspected.root.scalar_fields
    ] == ["id"]  # fmt: skip


def test_planner_resolves_union_variants_and_rejects_ambiguous_union() -> None:
    """
    Choose a concrete union member and reject ambiguous selections.
    """

    union_type = PlannerParentType | PlannerDependencyType
    selected = _info(
        FieldNode(
            name=None,
            selections=[
                FieldNode(
                    name="child_values",
                    selections=[],
                )
            ],
            type_condition=SimpleNamespace(name="PlannerDependencyType"),
        )
    )

    plan = SelectionPlanner(type_registry=planner_registry).plan(
        info=selected,
        root_type=cast(type, union_type),
    )

    assert plan.root.strawberry_type is PlannerDependencyType
    with pytest.raises(ConfigurationError, match="does not identify"):
        SelectionPlanner(type_registry=planner_registry).plan(
            info=_info(
                FieldNode(
                    name="id",
                    selections=[],
                )
            ),
            root_type=cast(type, union_type),
        )

    class Unknown:
        """
        A type that has no registered projection.
        """

        pass

    with pytest.raises(Exception, match="not registered"):
        SelectionPlanner(type_registry=planner_registry).plan(
            info=_info(
                FieldNode(
                    name="id",
                    selections=[],
                )
            ),
            root_type=Unknown,
        )


def test_planner_rejects_conflicting_response_aliases() -> None:
    """
    Reject conflicting fields that use the same response alias.
    """

    with pytest.raises(Exception, match="Conflicting GraphQL selections"):
        SelectionPlanner(type_registry=planner_registry).plan(
            info=_info(
                FieldNode(
                    name="id",
                    selections=[],
                    alias="value",
                ),
                FieldNode(
                    name="name",
                    selections=[],
                    alias="value",
                ),
            ),
            root_type=PlannerParentType,
        )


def test_iterative_fingerprint_handles_deep_fragment_syntax() -> None:
    """
    Fingerprint deeply nested fragments without exhausting the call stack.
    """

    field = FieldNode(
        name="id",
        selections=[],
    )
    for _ in range(105):
        field = FieldNode(
            name=None,
            selections=[field],
            type_condition=SimpleNamespace(name="PlannerParentType"),
        )

    plan = SelectionPlanner(
        type_registry=planner_registry,
        limits=_limits(max_nodes=200),
    ).plan(
        info=_info(field),
        root_type=PlannerParentType,
        use_cache=False,
    )

    assert plan.cost.max_depth == 1
    assert serialize_field_for_hash(field=field)


def test_directive_wrappers_and_callable_names_are_normalized() -> None:
    """
    Normalize wrapped directive values and callable field names.
    """

    included = FieldNode(
        name="name",
        selections=[],
        directives=[
            SimpleNamespace(
                name=SimpleNamespace(value="include"),
                arguments={"if": SimpleNamespace(value=True)},
            )
        ],
    )
    callable_name = FieldNode(
        name="placeholder",
        selections=[],
    )
    callable_name.name = lambda: "id"  # type: ignore[assignment]

    plan = SelectionPlanner(type_registry=planner_registry).plan(
        info=_info(included, callable_name),
        root_type=PlannerParentType,
        use_cache=False,
    )

    assert [
        field.name
        for field in plan.root.scalar_fields
    ] == ["name", "id"]  # fmt: skip


def test_convenience_plan_cache_can_be_observed_and_cleared() -> None:
    """
    Inspect and clear the default plan cache.
    """

    local_registry = TypeRegistry()
    local_registry.register(
        strawberry_type=PlannerChildType,
        sqlalchemy_model=PlannerChild,
    )
    local_registry.register(
        strawberry_type=PlannerParentType,
        sqlalchemy_model=PlannerParent,
    )
    info = _info(
        FieldNode(
            name="id",
            selections=[],
        )
    )

    first = analyze_query_plan(
        info=info,
        root_type=PlannerParentType,
        type_registry=local_registry,
    )
    second = analyze_query_plan(
        info=info,
        root_type=PlannerParentType,
        type_registry=local_registry,
    )
    assert second is first
    assert get_analysis_cache_stats(type_registry=local_registry).hits == 1

    clear_analysis_cache(type_registry=local_registry)
    assert get_analysis_cache_stats(type_registry=local_registry).size == 0
    clear_analysis_cache()
