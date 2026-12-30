from __future__ import annotations

from dataclasses import FrozenInstanceError, dataclass
from types import SimpleNamespace
from typing import TYPE_CHECKING, Annotated, Any, cast

import pytest
import strawberry

from sqlalchemy import (
    ForeignKey,
    Integer,
    String,
    create_engine,
    event,
    literal,
)
from sqlalchemy.dialects import postgresql
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    Session,
    mapped_column,
    relationship,
)
from strawberry.types import Info

from graphsql import (
    FilterJoinSpec,
    GraphQLMappingError,
    GraphSQL,
    QuerySpec,
    SelectionPlanner,
    SQLCompiler,
    TypeRegistry,
    auto_resolve,
    depends_on,
    join,
)
from graphsql.types import extra_label, flatten_label


class Base(DeclarativeBase):
    """
    Основа тестовых моделей SQLAlchemy.
    """

    pass


class CompilerParent(Base):
    """
    Модель CompilerParent для проверки SQL.
    """

    __tablename__ = "test_graphsql_compiler_parent"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(length=32))
    unselected_required: Mapped[str] = mapped_column(String(length=32))
    children: Mapped[list[CompilerChild]] = relationship(
        back_populates="parent"
    )


class CompilerChild(Base):
    """
    Модель CompilerChild для проверки SQL.
    """

    __tablename__ = "test_graphsql_compiler_child"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    parent_id: Mapped[int] = mapped_column(
        ForeignKey(column="test_graphsql_compiler_parent.id")
    )
    value: Mapped[str] = mapped_column(String(length=32))
    unselected_required: Mapped[str] = mapped_column(String(length=32))
    parent: Mapped[CompilerParent] = relationship(back_populates="children")


class CompilerDetail(Base):
    """
    Модель CompilerDetail для проверки SQL.
    """

    __tablename__ = "test_graphsql_compiler_detail"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    label: Mapped[str] = mapped_column(String(length=32))


class CompilerDualParent(Base):
    """
    Модель CompilerDualParent для проверки SQL.
    """

    __tablename__ = "test_graphsql_compiler_dual_parent"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    first_id: Mapped[int | None] = mapped_column(
        ForeignKey(column="test_graphsql_compiler_detail.id")
    )
    second_id: Mapped[int | None] = mapped_column(
        ForeignKey(column="test_graphsql_compiler_detail.id")
    )
    first: Mapped[CompilerDetail | None] = relationship(foreign_keys=[first_id])
    second: Mapped[CompilerDetail | None] = relationship(
        foreign_keys=[second_id]
    )


compiler_registry = TypeRegistry()


@auto_resolve(
    sqlalchemy_model=CompilerChild,
    type_registry=compiler_registry,
)
@strawberry.type
class CompilerChildType:
    """
    Проекция CompilerChildType для проверки SQL.
    """

    if TYPE_CHECKING:
        _value: str

    id: int

    @strawberry.field
    @depends_on("value")
    def display_value(self) -> str:
        """
        Вернуть значение из скрытой зависимости.
        """

        return self._value


@auto_resolve(
    sqlalchemy_model=CompilerParent,
    type_registry=compiler_registry,
)
@strawberry.type
class CompilerParentType:
    """
    Проекция CompilerParentType для проверки SQL.
    """

    id: int
    name: str
    children: Annotated[
        list[CompilerChildType],
        join(
            table_name="test_graphsql_compiler_child",
            relationship_attr="children",
        ),
    ]


@auto_resolve(
    sqlalchemy_model=CompilerDualParent,
    type_registry=compiler_registry,
)
@strawberry.type
class CompilerDualParentType:
    """
    Проекция CompilerDualParentType для проверки SQL.
    """

    id: int
    first_label: Annotated[
        str | None,
        join(
            table_name="test_graphsql_compiler_detail",
            relationship_attr="first",
            flatten="label",
        ),
    ] = None
    second_label: Annotated[
        str | None,
        join(
            table_name="test_graphsql_compiler_detail",
            relationship_attr="second",
            flatten="label",
        ),
    ] = None


@dataclass
class FieldNode:
    """
    Поле тестового дерева выбора.
    """

    name: str
    selections: list[FieldNode]


def _info(*fields: FieldNode) -> Info:
    """
    Собрать контекст выбора полей.
    """

    return cast(
        Info,
        SimpleNamespace(
            selected_fields=[
                FieldNode(
                    name="root",
                    selections=list(fields),
                )
            ],
            context=SimpleNamespace(
                limit=None,
                offset=None,
            ),
        ),
    )


def _sql(statement: Any) -> str:
    """
    Скомпилировать SQL для сравнения.
    """

    return str(
        statement.compile(
            dialect=cast(type[Dialect], postgresql.dialect)(),
            compile_kwargs={"literal_binds": True},
        )
    )


def _by_name(
    model: type[CompilerParent],
    _value: object,
) -> list[Any]:
    """
    Отсортировать по имени.
    """

    return [model.name.asc()]


def test_sql_compiler_separates_result_and_count_semantics() -> None:
    """
    Проверить разделение запросов данных и количества.
    """

    plan = SelectionPlanner(type_registry=compiler_registry).plan(
        info=_info(
            FieldNode(
                name="id",
                selections=[],
            ),
            FieldNode(
                name="children",
                selections=[
                    FieldNode(
                        name="display_value",
                        selections=[],
                    )
                ],
            ),
        ),
        root_type=CompilerParentType,
    )
    spec = QuerySpec(
        predicates=(CompilerParent.id > 0,),
        ordering=(CompilerParent.name.desc(),),
        limit=10,
        offset=5,
        extra_projections=(literal(True).label("selected"),),
    )
    compiler = SQLCompiler()

    result_sql = _sql(
        compiler.compile_result(
            plan=plan,
            spec=spec,
        )
    )
    count_sql = _sql(
        compiler.compile_count(
            plan=plan,
            spec=spec,
        )
    )

    assert "ORDER BY" in result_sql
    assert "LIMIT 10" in result_sql
    assert "OFFSET 5" in result_sql
    assert "selected" in result_sql
    assert CompilerChild.__tablename__ not in count_sql
    assert "ORDER BY" not in count_sql
    assert "LIMIT" not in count_sql
    assert "selected" not in count_sql


def test_sql_compiler_loads_only_selected_and_dependency_columns() -> None:
    """
    Проверить точную выборку столбцов и зависимостей.
    """

    engine = create_engine(url="sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(bind=engine) as session:
        parent = CompilerParent(
            id=1,
            name="parent",
            unselected_required="root-secret",
        )
        parent.children = [
            CompilerChild(
                id=2,
                value="visible",
                unselected_required="child-secret",
            ),
        ]
        session.add(parent)
        session.commit()

    plan = SelectionPlanner(type_registry=compiler_registry).plan(
        info=_info(
            FieldNode(
                name="id",
                selections=[],
            ),
            FieldNode(
                name="children",
                selections=[
                    FieldNode(
                        name="display_value",
                        selections=[],
                    )
                ],
            ),
        ),
        root_type=CompilerParentType,
    )
    statements: list[str] = []

    def capture_sql(
        _conn: Any,
        _cursor: Any,
        statement: str,
        _parameters: Any,
        _context: Any,
        _many: bool,
    ) -> None:
        """
        Сохранить текст выполненного запроса.
        """

        statements.append(statement)

    event.listen(engine, "before_cursor_execute", capture_sql)
    try:
        with Session(bind=engine) as session:
            parent = session.execute(
                SQLCompiler().compile_result(
                    plan=plan,
                    spec=QuerySpec(limit=100),
                )
            ).scalar_one()
            assert parent.children[0].value == "visible"
    finally:
        event.remove(engine, "before_cursor_execute", capture_sql)

    root_sql, child_sql = statements
    assert "unselected_required" not in root_sql
    assert "unselected_required" not in child_sql
    assert "value" in child_sql


def test_filter_join_is_explicit_and_counted_independently_from_selection() -> (
    None
):
    """
    Проверить применение явных соединений в подсчёте.
    """

    plan = SelectionPlanner(type_registry=compiler_registry).plan(
        info=_info(
            FieldNode(
                name="id",
                selections=[],
            ),
            FieldNode(
                name="children",
                selections=[
                    FieldNode(
                        name="id",
                        selections=[],
                    )
                ],
            ),
        ),
        root_type=CompilerParentType,
    )
    compiler = SQLCompiler()

    selection_count_sql = _sql(
        compiler.compile_count(
            plan=plan,
            spec=QuerySpec(),
        )
    )
    filter_count_sql = _sql(
        compiler.compile_count(
            plan=plan,
            spec=QuerySpec(filter_joins=(FilterJoinSpec(("children",)),)),
        )
    )

    assert CompilerChild.__tablename__ not in selection_count_sql
    assert CompilerChild.__tablename__ in filter_count_sql


def test_paginated_to_many_filter_join_requires_exists_predicate() -> None:
    """
    Проверить запрет размножения корней при пагинации.
    """

    plan = SelectionPlanner(type_registry=compiler_registry).plan(
        info=_info(
            FieldNode(
                name="id",
                selections=[],
            )
        ),
        root_type=CompilerParentType,
    )

    with pytest.raises(GraphQLMappingError, match="EXISTS"):
        SQLCompiler().compile_result(
            plan=plan,
            spec=QuerySpec(
                filter_joins=(FilterJoinSpec(("children",)),),
                limit=10,
            ),
        )


def test_ambiguous_filter_join_fails_before_emitting_sql() -> None:
    """
    Проверить отказ при неоднозначном соединении.
    """

    plan = SelectionPlanner(type_registry=compiler_registry).plan(
        info=_info(
            FieldNode(
                name="id",
                selections=[],
            )
        ),
        root_type=CompilerDualParentType,
    )

    with pytest.raises(GraphQLMappingError, match="same ORM model"):
        SQLCompiler().compile_count(
            plan=plan,
            spec=QuerySpec(
                filter_joins=(
                    FilterJoinSpec(("first",)),
                    FilterJoinSpec(("second",)),
                )
            ),
        )


def test_flatten_paths_to_same_table_use_distinct_deterministic_aliases() -> (
    None
):
    """
    Проверить разные псевдонимы путей к одной таблице.
    """

    engine = create_engine(url="sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(bind=engine) as session:
        session.add_all(
            [
                CompilerDetail(
                    id=1,
                    label="first",
                ),
                CompilerDetail(
                    id=2,
                    label="second",
                ),
                CompilerDualParent(
                    id=1,
                    first_id=1,
                    second_id=2,
                ),
            ]
        )
        session.commit()

    plan = SelectionPlanner(type_registry=compiler_registry).plan(
        info=_info(
            FieldNode(
                name="id",
                selections=[],
            ),
            FieldNode(
                name="first_label",
                selections=[],
            ),
            FieldNode(
                name="second_label",
                selections=[],
            ),
        ),
        root_type=CompilerDualParentType,
    )
    statement = SQLCompiler().compile_result(
        plan=plan,
        spec=QuerySpec(),
    )
    sql = _sql(statement)
    with Session(bind=engine) as session:
        row = session.execute(statement).one()

    assert "gsql_f_first_" in sql
    assert "gsql_f_second_" in sql
    assert row._mapping[flatten_label(field_name="first_label")] == "first"
    assert row._mapping[flatten_label(field_name="second_label")] == "second"
    assert CompilerDetail.__tablename__ not in _sql(
        SQLCompiler().compile_count(
            plan=plan,
            spec=QuerySpec(),
        )
    )


async def test_graphsql_fetch_maps_flatten_aliases() -> None:
    """
    Проверить чтение проекций по меткам.
    """

    engine = create_engine(url="sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(bind=engine) as session:
        session.add_all(
            [
                CompilerDetail(
                    id=1,
                    label="first",
                ),
                CompilerDetail(
                    id=2,
                    label="second",
                ),
                CompilerDualParent(
                    id=1,
                    first_id=1,
                    second_id=2,
                ),
            ]
        )
        session.commit()

        class SessionAdapter:
            """
            Тестовый объект SessionAdapter для проверки SQL.
            """

            async def execute(
                self,
                statement: Any,
            ) -> Any:
                """
                Выполнить запрос через тестовую сессию.
                """

                return session.execute(statement)

        graph_sql = GraphSQL.from_info(
            info=_info(
                FieldNode(
                    name="id",
                    selections=[],
                ),
                FieldNode(
                    name="first_label",
                    selections=[],
                ),
                FieldNode(
                    name="second_label",
                    selections=[],
                ),
            ),
            root_type=CompilerDualParentType,
            type_registry=compiler_registry,
        )
        result = await graph_sql.fetch_all(SessionAdapter())

    assert result[0].first_label == "first"
    assert result[0].second_label == "second"


def test_query_spec_is_immutable_and_graphsql_uses_plan_compiler() -> None:
    """
    Проверить неизменяемость спецификации при компиляции.
    """

    spec = QuerySpec()
    with pytest.raises(FrozenInstanceError):
        spec.limit = 1  # type: ignore[misc]

    original = GraphSQL.from_info(
        info=_info(
            FieldNode(
                name="id",
                selections=[],
            )
        ),
        root_type=CompilerParentType,
        type_registry=compiler_registry,
    )
    graph_sql = original
    graph_sql = graph_sql.apply_where(where_clause=CompilerParent.id > 0)
    graph_sql = graph_sql.apply_order(
        order_obj=True,
        build_order_fn=_by_name,
    )
    graph_sql = graph_sql.apply_pagination(limit=3)
    graph_sql = graph_sql.add_extra_field(
        field_name="selected",
        expression=literal(True),
    )

    result_sql = _sql(graph_sql.statement())
    count_sql = _sql(graph_sql.count_statement())

    assert original.spec.limit == original.limits.max_page_size
    assert original.spec.predicates == ()
    assert graph_sql is not original
    assert graph_sql.result_mapper is original.result_mapper
    assert "ORDER BY" in result_sql
    assert "LIMIT 3" in result_sql
    assert extra_label(field_name="selected") in result_sql
    assert "ORDER BY" not in count_sql
    assert "LIMIT" not in count_sql
    assert extra_label(field_name="selected") not in count_sql


def test_graphsql_keeps_result_and_count_transforms_separate() -> None:
    """
    Проверить независимость преобразований двух запросов.
    """

    graph_sql = GraphSQL.from_info(
        info=_info(
            FieldNode(
                name="id",
                selections=[],
            )
        ),
        root_type=CompilerParentType,
        type_registry=compiler_registry,
    )
    graph_sql = graph_sql.transform_result(
        transform=lambda statement: statement.where(CompilerParent.id < 10)
    )
    graph_sql = graph_sql.transform_count(
        transform=lambda statement: statement.where(CompilerParent.id < 20)
    )

    result_sql = _sql(graph_sql.statement())
    count_sql = _sql(graph_sql.count_statement())

    assert "< 10" in result_sql
    assert "< 20" not in result_sql
    assert "< 20" in count_sql
    assert "< 10" not in count_sql
