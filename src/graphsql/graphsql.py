"""Immutable GraphSQL facade for plan, statement, and result orchestration."""

from __future__ import annotations

import inspect

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field, replace
from typing import Any

from sqlalchemy import Select
from strawberry import UNSET
from strawberry.types import Info

from .analyzers import analyze_query_plan
from .builders import SQLCompiler
from .converters import CompiledResultMapper
from .exceptions import GraphQLMappingError, QueryLimitError
from .logger import get_logger
from .registry import TypeRegistry, registry
from .types import (
    DEFAULT_QUERY_LIMITS,
    ExtraProjectionSpec,
    FilterJoinSpec,
    QueryLimits,
    QueryPlan,
    QuerySpec,
    SelectionNode,
    extra_label,
)


logger = get_logger(__name__)


def _render_sql(
    statement: Select[Any],
    dialect: Any | None = None,
    *,
    literal_binds: bool = False,
) -> str:
    """
    Render SQL for diagnostics with parameter placeholders by default.
    """

    compile_kwargs = {"literal_binds": True} if literal_binds else {}
    try:
        compiled = statement.compile(
            dialect=dialect,
            compile_kwargs=compile_kwargs,
        )
    except Exception as exc:
        raise GraphQLMappingError(
            f"Could not compile SQL diagnostic: {exc}"
        ) from exc

    return " ".join(str(compiled).split())


@dataclass(
    frozen=True,
    slots=True,
)
class GraphSQL:
    """
    An immutable SQLAlchemy query and result mapper for a Strawberry selection.

    Create a query with GraphSQL.from_info inside a resolver. Keep the return
    value of each operation to apply filters, ordering and pagination. The
    application owns the session and supplies access predicates.
    """

    root_model: type[Any]
    plan: QueryPlan
    type_registry: TypeRegistry = field(default_factory=lambda: registry)
    limits: QueryLimits = DEFAULT_QUERY_LIMITS
    spec: QuerySpec = field(default_factory=QuerySpec)
    extra_projections: tuple[ExtraProjectionSpec, ...] = ()
    _result_mapper: CompiledResultMapper | None = field(
        default=None,
        repr=False,
        compare=False,
    )

    def __post_init__(self) -> None:
        """
        Check the root model, set the page limit and prepare the result mapper.
        """

        if self.plan.root.sqlalchemy_model is not self.root_model:
            raise GraphQLMappingError(
                f"QueryPlan root {self.plan.root.sqlalchemy_model.__name__} "
                f"does not match {self.root_model.__name__}"
            )
        if self.spec.limit is None:
            object.__setattr__(
                self,
                "spec",
                replace(self.spec, limit=self.limits.max_page_size),
            )
        if self._result_mapper is None:
            object.__setattr__(
                self,
                "_result_mapper",
                CompiledResultMapper(
                    plan=self.plan,
                    registry=self.type_registry,
                ),
            )

    @property
    def result_mapper(self) -> CompiledResultMapper:
        """
        Return the compiled mapper for this selection and its projections.
        """

        mapper = self._result_mapper
        if mapper is None:
            raise GraphQLMappingError(
                "GraphSQL result mapper was not initialized"
            )

        return mapper

    @classmethod
    def from_info(
        cls,
        info: Info[Any, Any],
        root_type: type[Any],
        pagination_field: str = "items",
        *,
        type_registry: TypeRegistry = registry,
        limits: QueryLimits = DEFAULT_QUERY_LIMITS,
    ) -> GraphSQL:
        """
        Build a query from the active Strawberry resolver and its result type.

        Use the registry that owns root_type. For a paginated response,
        pagination_field names the field containing the selected items.
        """

        plan = analyze_query_plan(
            info=info,
            root_type=root_type,
            pagination_items_field=pagination_field,
            type_registry=type_registry,
            limits=limits,
        )

        return cls(
            root_model=plan.root.sqlalchemy_model,
            plan=plan,
            type_registry=type_registry,
            limits=limits,
            spec=QuerySpec(limit=limits.max_page_size),
        )

    def apply_filter(
        self,
        filter_obj: Any,
        build_where_fn: Any,
    ) -> GraphSQL:
        """
        Build a predicate for both data and count queries from an application
        filter.

        The callback receives the root model and filter value. None and
        Strawberry UNSET leave the query unchanged.
        """

        if filter_obj is None or filter_obj is UNSET:
            return self

        where_clause = build_where_fn(self.root_model, filter_obj)

        return self.apply_where(where_clause=where_clause)

    def apply_order(
        self,
        order_obj: Any,
        build_order_fn: Any,
    ) -> GraphSQL:
        """
        Append ordering expressions returned by the application's order builder.
        """

        if order_obj is None or order_obj is UNSET:
            return self

        clauses = tuple(build_order_fn(self.root_model, order_obj) or ())
        if not clauses:
            return self

        return replace(
            self,
            spec=replace(self.spec, ordering=(*self.spec.ordering, *clauses)),
        )

    def apply_pagination(
        self,
        info: Info[Any, Any] | None = None,
        *,
        limit: int | None = None,
        offset: int | None = None,
    ) -> GraphSQL:
        """
        Set the page size and offset, using context attributes for omitted
        values.

        Both values must be nonnegative. A limit above max_page_size raises
        QueryLimitError.
        """

        if info is not None:
            if limit is None:
                limit = getattr(info.context, "limit", None)
            if offset is None:
                offset = getattr(info.context, "offset", None)
        if limit is not None and limit < 0:
            raise ValueError(
                "Pagination limit must be greater than or equal to 0"
            )
        if offset is not None and offset < 0:
            raise ValueError(
                "Pagination offset must be greater than or equal to 0"
            )
        if limit is not None and limit > self.limits.max_page_size:
            raise QueryLimitError(
                message=f"Pagination limit {limit} exceeds max_page_size",
                limit_name="max_page_size",
                limit=self.limits.max_page_size,
                actual=limit,
            )
        if limit is None and offset is None:
            return self

        return replace(
            self,
            spec=replace(
                self.spec,
                limit=self.spec.limit if limit is None else limit,
                offset=self.spec.offset if offset is None else offset,
            ),
        )

    def apply_where(
        self,
        where_clause: Any,
    ) -> GraphSQL:
        """
        Apply a SQLAlchemy predicate to both the data and count statements.
        """

        if where_clause is None or where_clause is True:
            return self

        return replace(
            self,
            spec=replace(
                self.spec,
                predicates=(*self.spec.predicates, where_clause),
            ),
        )

    def add_column(
        self,
        expression: Any,
        label: str | None = None,
    ) -> GraphSQL:
        """
        Append an SQL expression to the result rows, optionally with a label.
        """

        if expression is None:
            return self

        projected = expression.label(label) if label else expression

        return replace(
            self,
            spec=replace(
                self.spec,
                extra_projections=(*self.spec.extra_projections, projected),
            ),
        )

    def add_columns(
        self,
        *expressions: Any,
    ) -> GraphSQL:
        """
        Append multiple SQL expressions to the result rows.
        """

        result = self
        for expression in expressions:
            result = result.add_column(expression=expression)

        return result

    def add_extra_field(
        self,
        field_name: str,
        expression: Any,
        default: Any = None,
    ) -> GraphSQL:
        """
        Map an SQL expression to a named response field with an optional
        default.
        """

        if expression is None:
            raise GraphQLMappingError(
                f"Extra projection {field_name!r} requires a SQL expression"
            )

        projection = ExtraProjectionSpec(
            field_name=field_name,
            label=extra_label(field_name=field_name),
            default=default,
        )
        labeled_expression = expression.label(projection.label)

        return replace(
            self,
            spec=replace(
                self.spec,
                extra_projections=(
                    *self.spec.extra_projections,
                    labeled_expression,
                ),
            ),
            extra_projections=(*self.extra_projections, projection),
        )

    def require_filter_join(
        self,
        *path: str,
        is_outer: bool = False,
    ) -> GraphSQL:
        """
        Include a relationship path needed by a filter in both statements.
        """

        join_spec = FilterJoinSpec(tuple(path), is_outer=is_outer)

        return replace(
            self,
            spec=replace(
                self.spec,
                filter_joins=(*self.spec.filter_joins, join_spec),
            ),
        )

    def transform_result(
        self,
        transform: Callable[[Select[Any]], Select[Any]],
    ) -> GraphSQL:
        """
        Register a transformation of the data statement only.
        """

        return replace(
            self,
            spec=replace(
                self.spec,
                result_transforms=(*self.spec.result_transforms, transform),
            ),
        )

    def transform_count(
        self,
        transform: Callable[[Select[Any]], Select[Any]],
    ) -> GraphSQL:
        """
        Register a transformation of the query used to count matching rows.
        """

        return replace(
            self,
            spec=replace(
                self.spec,
                count_transforms=(*self.spec.count_transforms, transform),
            ),
        )

    def statement(
        self,
        *,
        log_sql: bool = False,
        dialect: Any | None = None,
    ) -> Select[Any]:
        """
        Build the data statement without executing it.
        """

        statement = SQLCompiler().compile_result(
            plan=self.plan,
            spec=self.spec,
        )
        if log_sql:
            sql = _render_sql(
                statement=statement,
                dialect=dialect,
            )
            model = self.root_model.__name__
            logger.info(f"[GraphSQL] SQL for {model}: {sql}")

        return statement

    def count_statement(
        self,
        *,
        log_sql: bool = False,
        dialect: Any | None = None,
    ) -> Select[Any]:
        """
        Build a count statement for the matching roots before pagination.
        """

        statement = SQLCompiler().compile_count(
            plan=self.plan,
            spec=self.spec,
        )
        if log_sql:
            sql = _render_sql(
                statement=statement,
                dialect=dialect,
            )
            model = self.root_model.__name__
            logger.info(f"[GraphSQL] count SQL for {model}: {sql}")

        return statement

    def diagnostic_sql(
        self,
        *,
        count: bool = False,
        dialect: Any | None = None,
        literal_binds: bool = False,
    ) -> str:
        """
        Render the data or count statement as SQL for inspection.

        Placeholders preserve bound parameters by default. Use literal_binds
        only with values that are safe to display.
        """

        statement = self.count_statement() if count else self.statement()

        return _render_sql(
            statement=statement,
            dialect=dialect,
            literal_binds=literal_binds,
        )

    def validate(
        self,
        raise_on_missing: bool = True,
    ) -> GraphSQL:
        """
        Return this query after checking for selected fields without a mapping.

        Raise GraphQLMappingError by default. Set raise_on_missing=False to log
        a warning and continue.
        """

        missing = tuple(
            field_name
            for node in self._plan_nodes()
            for field_name in node.missing_fields
        )
        if missing and raise_on_missing:
            raise GraphQLMappingError(f"Unmapped fields: {missing}")
        if missing:
            logger.warning(f"Missing fields ignored: {missing}")

        return self

    async def fetch_all(
        self,
        session: Any,
    ) -> list[Any]:
        """
        Execute the data statement and map the page to Strawberry objects.
        """

        result = await session.execute(self.statement())

        return self.result_mapper.map_result(
            result=result,
            extra_projections=self.extra_projections,
        )

    async def stream(
        self,
        session: Any,
        *,
        partition_size: int = 500,
    ) -> AsyncIterator[Any]:
        """
        Yield mapped objects from an asynchronous SQLAlchemy result in batches.

        Keep the session open while iterating. If iteration stops early, close
        the async generator to release the database cursor.
        """

        if partition_size < 1:
            raise ValueError("partition_size must be greater than 0")

        stream_method = getattr(session, "stream", None)
        if stream_method is None:
            raise GraphQLMappingError(
                "Session does not support SQLAlchemy streaming"
            )

        result = await stream_method(
            self.statement().execution_options(yield_per=partition_size)
        )
        try:
            if self.result_mapper.root.flatten_fields or self.extra_projections:
                async for partition in result.partitions(partition_size):
                    for item in self.result_mapper.map_rows(
                        rows=partition,
                        extra_projections=self.extra_projections,
                    ):
                        yield item
                return
            scalar_result = result.scalars()
            async for partition in scalar_result.partitions(partition_size):
                for item in self.result_mapper.map_many(orm_objects=partition):
                    yield item
        finally:
            close = getattr(result, "close", None)
            if close is not None:
                close_result = close()
                if inspect.isawaitable(close_result):
                    await close_result

    def _plan_nodes(self) -> tuple[SelectionNode, ...]:
        """
        Traverse the nodes in the selection plan.
        """

        nodes: list[SelectionNode] = []
        stack = [self.plan.root]
        while stack:
            node = stack.pop()
            nodes.append(node)
            stack.extend(reversed(node.children))

        return tuple(nodes)
