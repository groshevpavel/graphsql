"""Stateless compilation of path-aware plans to SQLAlchemy statements."""

from __future__ import annotations

import re
import hashlib

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, cast

from sqlalchemy import Select, func, inspect, select
from sqlalchemy.orm import aliased, load_only, raiseload, selectinload

from .exceptions import GraphQLMappingError
from .types import (
    FilterJoinSpec,
    QueryPlan,
    QuerySpec,
    SelectionNode,
    flatten_label,
)


if TYPE_CHECKING:
    from sqlalchemy.orm import Mapper


@dataclass(slots=True)
class _LoaderNode:
    """
    A mutable node in the relationship loader tree used during compilation.
    """

    model: type[Any]
    relationship_name: str | None = None
    columns: dict[str, Any] = field(default_factory=dict)
    children: dict[str, _LoaderNode] = field(default_factory=dict)


class SQLCompiler:
    """
    Compile a selection plan and query options into SQLAlchemy statements.
    """

    def compile_result(
        self,
        plan: QueryPlan,
        spec: QuerySpec | None = None,
    ) -> Select[Any]:
        """
        Build the data statement with filters, loaders, ordering and pagination.
        """

        effective_spec = spec or QuerySpec()
        root_model = plan.root.sqlalchemy_model
        self._validate_result_filter_joins(
            root_model=root_model,
            spec=effective_spec,
        )
        loader_tree = self._build_loader_tree(plan=plan)
        statement: Select[Any] = select(root_model)

        if loader_tree.columns:
            statement = statement.options(
                load_only(*loader_tree.columns.values())
            )

        statement = statement.options(raiseload("*"))
        relationship_options = [
            self._build_loader_option(
                parent_model=root_model,
                node=child,
            )
            for child in loader_tree.children.values()
        ]
        if relationship_options:
            statement = statement.options(*relationship_options)

        statement = self._apply_flatten_projections(
            statement=statement,
            plan=plan,
        )
        statement = self._apply_filter_joins(
            statement=statement,
            root_model=root_model,
            joins=effective_spec.filter_joins,
        )
        if effective_spec.predicates:
            statement = statement.where(*effective_spec.predicates)
        if effective_spec.extra_projections:
            statement = statement.add_columns(*effective_spec.extra_projections)
        if effective_spec.ordering:
            statement = statement.order_by(*effective_spec.ordering)
        if effective_spec.limit is not None:
            statement = statement.limit(effective_spec.limit)
        if effective_spec.offset is not None:
            statement = statement.offset(effective_spec.offset)

        for transform in effective_spec.result_transforms:
            statement = transform(statement)

        return statement

    def compile_count(
        self,
        plan: QueryPlan,
        spec: QuerySpec | None = None,
    ) -> Select[Any]:
        """
        Build a statement that counts matching root objects before pagination.
        """

        effective_spec = spec or QuerySpec()
        root_model = plan.root.sqlalchemy_model
        if (
            not effective_spec.filter_joins
            and not effective_spec.count_transforms
        ):
            statement = select(func.count().label("count")).select_from(
                root_model
            )
            if effective_spec.predicates:
                statement = statement.where(*effective_spec.predicates)
            return statement

        primary_keys = self._primary_key_attributes(model=root_model)
        base: Select[Any] = (
            select(*primary_keys).select_from(root_model)
            if primary_keys
            else select(1).select_from(root_model)
        )
        base = self._apply_filter_joins(
            statement=base,
            root_model=root_model,
            joins=effective_spec.filter_joins,
        )
        if effective_spec.predicates:
            base = base.where(*effective_spec.predicates)

        for transform in effective_spec.count_transforms:
            base = transform(base)

        base = base.order_by(None)
        if primary_keys:
            base = base.distinct()

        return select(func.count().label("count")).select_from(base.subquery())

    def _build_loader_tree(
        self,
        plan: QueryPlan,
    ) -> _LoaderNode:
        """
        Collect the columns and relationships needed at each path.
        """

        root = _LoaderNode(model=plan.root.sqlalchemy_model)
        self._add_primary_keys(node=root)

        def visit(
            selection_node: SelectionNode,
            loader_node: _LoaderNode,
            ancestors: tuple[tuple[SelectionNode, _LoaderNode], ...],
        ) -> None:
            """
            Collect dependencies for this node and its descendants.
            """

            self._add_primary_keys(node=loader_node)
            for selection in selection_node.scalar_fields:
                attribute = selection.binding.sqlalchemy_attribute
                if attribute is not None:
                    loader_node.columns.setdefault(
                        self._attribute_key(attribute=attribute), attribute
                    )

            for selection in selection_node.manual_fields:
                metadata = selection.binding.metadata
                for column_name in metadata.get_root_dependencies():
                    self._add_named_column(
                        node=loader_node,
                        column_name=column_name,
                    )
                for (
                    relationship_name,
                    columns,
                ) in metadata.get_related_dependencies().items():
                    dependency_node = self._ensure_loader_child(
                        parent=loader_node,
                        relationship_name=relationship_name,
                    )
                    for column_name in columns:
                        self._add_named_column(
                            node=dependency_node,
                            column_name=column_name,
                        )
                for parent_dependency in metadata.parent_depends_on:
                    source = next(
                        (
                            ancestor_loader
                            for ancestor_selection, ancestor_loader in reversed(
                                ancestors
                            )
                            if ancestor_selection.sqlalchemy_model
                            is parent_dependency.model
                        ),
                        None,
                    )
                    if source is not None:
                        for column_name in parent_dependency.columns:
                            self._add_named_column(
                                node=source,
                                column_name=column_name,
                            )

            if selection_node is not plan.root:
                for selection in selection_node.flatten_fields:
                    metadata = selection.binding.metadata
                    if (
                        metadata.relationship_attr is not None
                        and metadata.flatten_column is not None
                    ):
                        flatten_node = self._ensure_loader_child(
                            parent=loader_node,
                            relationship_name=metadata.relationship_attr,
                        )
                        self._add_named_column(
                            node=flatten_node,
                            column_name=metadata.flatten_column,
                        )

            next_ancestors = ancestors + ((selection_node, loader_node),)
            for child_selection in selection_node.children:
                relationship = child_selection.relationship
                if relationship is None:
                    continue
                relationship_name = (
                    relationship.binding.metadata.relationship_attr
                    or relationship.name
                )
                child_loader = self._ensure_loader_child(
                    parent=loader_node,
                    relationship_name=relationship_name,
                )
                visit(child_selection, child_loader, next_ancestors)

        visit(plan.root, root, ())

        return root

    def _ensure_loader_child(
        self,
        parent: _LoaderNode,
        relationship_name: str,
    ) -> _LoaderNode:
        """
        Find or create the loader node for a relationship.
        """

        existing = parent.children.get(relationship_name)
        if existing is not None:
            return existing

        relationship = getattr(parent.model, relationship_name)
        child = _LoaderNode(
            model=relationship.property.mapper.class_,
            relationship_name=relationship_name,
        )
        self._add_primary_keys(node=child)
        parent.children[relationship_name] = child

        return child

    def _build_loader_option(
        self,
        parent_model: type[Any],
        node: _LoaderNode,
    ) -> Any:
        """
        Configure batched relationship loading for one branch.
        """

        relationship = getattr(parent_model, cast(str, node.relationship_name))
        loader = selectinload(relationship)
        if node.columns:
            loader = loader.load_only(*node.columns.values())
        if node.children:
            loader = loader.options(
                *(
                    self._build_loader_option(
                        parent_model=node.model,
                        node=child,
                    )
                    for child in node.children.values()
                )
            )

        return loader.raiseload("*")

    def _apply_flatten_projections(
        self,
        statement: Select[Any],
        plan: QueryPlan,
    ) -> Select[Any]:
        """
        Add scalar projections from related tables to the data statement.
        """

        flatten_selections: list[tuple[tuple[str, ...], Any]] = []
        stack = [plan.root]
        while stack:
            node = stack.pop()
            if node is plan.root:
                for selection in node.flatten_fields:
                    relationship_name = (
                        selection.binding.metadata.relationship_attr
                    )
                    if relationship_name is not None:
                        flatten_selections.append(
                            (node.orm_path + (relationship_name,), selection)
                        )
            stack.extend(reversed(node.children))

        unique = {
            (path, selection.name): (path, selection)
            for path, selection in flatten_selections
        }
        aliases: dict[tuple[str, ...], Any] = {}
        models: dict[tuple[str, ...], type[Any]] = {
            (): plan.root.sqlalchemy_model
        }
        for path, _selection in sorted(
            unique.values(), key=lambda item: item[0]
        ):
            for index, relationship_name in enumerate(path, start=1):
                prefix = path[:index]
                if prefix in aliases:
                    continue
                parent_path = path[: index - 1]
                parent_entity = aliases.get(
                    parent_path, plan.root.sqlalchemy_model
                )
                parent_model = models[parent_path]
                relationship = getattr(parent_entity, relationship_name)
                target_model = getattr(
                    parent_model, relationship_name
                ).property.mapper.class_
                target_alias = aliased(
                    element=target_model,
                    name=self._flatten_alias(path=prefix),
                )
                statement = statement.outerjoin(
                    target_alias, relationship.of_type(target_alias)
                )
                aliases[prefix] = target_alias
                models[prefix] = target_model

        for path, selection in unique.values():
            flatten_column = selection.binding.metadata.flatten_column
            if flatten_column is not None:
                statement = statement.add_columns(
                    getattr(aliases[path], flatten_column).label(
                        flatten_label(field_name=selection.name)
                    )
                )

        return statement

    @staticmethod
    def _apply_filter_joins(
        statement: Select[Any],
        root_model: type[Any],
        joins: tuple[FilterJoinSpec, ...],
    ) -> Select[Any]:
        """
        Apply the joins required by filter predicates.
        """

        normalized = SQLCompiler._normalize_filter_joins(
            root_model=root_model,
            joins=joins,
        )
        applied: set[tuple[str, ...]] = set()
        for join_spec in normalized:
            current_model = root_model
            for index, relationship_name in enumerate(join_spec.path, start=1):
                prefix = join_spec.path[:index]
                relationship = getattr(current_model, relationship_name)
                if prefix not in applied:
                    statement = statement.join(
                        relationship, isouter=join_spec.is_outer
                    )
                    applied.add(prefix)
                current_model = relationship.property.mapper.class_

        return statement

    @staticmethod
    def _normalize_filter_joins(
        root_model: type[Any],
        joins: tuple[FilterJoinSpec, ...],
    ) -> tuple[FilterJoinSpec, ...]:
        """
        Validate filter join paths and remove duplicates.
        """

        prefix_outer: dict[tuple[str, ...], bool] = {}
        target_paths: dict[type[Any], tuple[str, ...]] = {}
        for join_spec in joins:
            current_model = root_model
            path_models = {root_model}
            for index, relationship_name in enumerate(join_spec.path, start=1):
                prefix = join_spec.path[:index]
                relationship = getattr(current_model, relationship_name)
                target_model = relationship.property.mapper.class_
                if target_model in path_models:
                    raise GraphQLMappingError(
                        f"Recursive path {prefix!r} requires EXISTS"
                    )
                existing_path = target_paths.get(target_model)
                if existing_path is not None and existing_path != prefix:
                    raise GraphQLMappingError(
                        "Filter joins on the same ORM model require "
                        "alias-bound predicates and are not supported"
                    )
                target_paths[target_model] = prefix
                path_models.add(target_model)
                prefix_outer[prefix] = (
                    prefix_outer.get(prefix, True) and join_spec.is_outer
                )
                current_model = target_model

        return tuple(
            FilterJoinSpec(path, is_outer=is_outer)
            for path, is_outer in sorted(
                prefix_outer.items(), key=lambda item: (len(item[0]), item[0])
            )
        )

    @staticmethod
    def _validate_result_filter_joins(
        root_model: type[Any],
        spec: QuerySpec,
    ) -> None:
        """
        Reject joins that could duplicate root rows on a result page.
        """

        if spec.limit is None and spec.offset is None:
            return

        for join_spec in spec.filter_joins:
            current_model = root_model
            for relationship_name in join_spec.path:
                relationship = getattr(current_model, relationship_name)
                if relationship.property.uselist:
                    raise GraphQLMappingError(
                        "A to-many join can duplicate roots. "
                        "Filter with relationship.any() or EXISTS."
                    )
                current_model = relationship.property.mapper.class_

    @staticmethod
    def _flatten_alias(path: tuple[str, ...]) -> str:
        """
        Derive a table alias from the relationship path.
        """

        raw_path = "_".join(path)
        readable = re.sub(r"[^a-zA-Z0-9_]", "_", raw_path)[:32]
        digest = hashlib.sha1(
            ".".join(path).encode(), usedforsecurity=False
        ).hexdigest()[:8]

        return f"gsql_f_{readable}_{digest}"

    @staticmethod
    def _attribute_key(attribute: Any) -> str:
        """
        Return the key of a mapped model attribute.
        """

        return cast(str, getattr(attribute, "key", str(attribute)))

    def _add_named_column(
        self,
        node: _LoaderNode,
        column_name: str,
    ) -> None:
        """
        Include a named column in the loader's selection.
        """

        attribute = getattr(node.model, column_name, None)
        if attribute is not None and hasattr(
            getattr(attribute, "property", None), "columns"
        ):
            node.columns.setdefault(
                self._attribute_key(attribute=attribute), attribute
            )

    def _add_primary_keys(
        self,
        node: _LoaderNode,
    ) -> None:
        """
        Include the primary key columns needed to identify each object.
        """

        for attribute in self._primary_key_attributes(model=node.model):
            node.columns.setdefault(
                self._attribute_key(attribute=attribute), attribute
            )

    @staticmethod
    def _primary_key_attributes(model: type[Any]) -> tuple[Any, ...]:
        """
        Return the attributes that make up the model's primary key.
        """

        mapper: Mapper[Any] = inspect(model)

        return tuple(
            getattr(model, mapper.get_property_by_column(column).key)
            for column in mapper.primary_key
        )
