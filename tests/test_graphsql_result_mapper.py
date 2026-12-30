from __future__ import annotations

from collections.abc import AsyncGenerator, AsyncIterator, Callable, Iterator
from dataclasses import dataclass
from types import SimpleNamespace
from typing import TYPE_CHECKING, Annotated, Any, cast

import pytest
import strawberry

from sqlalchemy import ForeignKey, Integer, String, create_engine, literal
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    Session,
    mapped_column,
    relationship,
)
from strawberry.types import Info

from graphsql import (
    CompiledResultMapper,
    ConversionError,
    GraphSQL,
    TypeRegistry,
    auto_resolve,
    column,
    depends_on,
    depends_on_parent,
    join,
)


class Base(DeclarativeBase):
    """
    Основа тестовых моделей SQLAlchemy.
    """

    pass


class MapperParent(Base):
    """
    Модель MapperParent для проверки результата.
    """

    __tablename__ = "test_graphsql_mapper_parent"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(length=32))
    children: Mapped[list[MapperChild]] = relationship(back_populates="parent")


class MapperChild(Base):
    """
    Модель MapperChild для проверки результата.
    """

    __tablename__ = "test_graphsql_mapper_child"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    parent_id: Mapped[int] = mapped_column(
        ForeignKey(column="test_graphsql_mapper_parent.id")
    )
    value: Mapped[str] = mapped_column(String(length=32))
    parent: Mapped[MapperParent] = relationship(back_populates="children")
    detail: Mapped[MapperDetail | None] = relationship(
        back_populates="child",
        uselist=False,
    )


class MapperDetail(Base):
    """
    Модель MapperDetail для проверки результата.
    """

    __tablename__ = "test_graphsql_mapper_detail"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    child_id: Mapped[int] = mapped_column(
        ForeignKey(column="test_graphsql_mapper_child.id")
    )
    label: Mapped[str] = mapped_column(String(length=32))
    child: Mapped[MapperChild] = relationship(back_populates="detail")


class MapperAliased(Base):
    """
    Модель MapperAliased для проверки результата.
    """

    __tablename__ = "test_graphsql_mapper_aliased"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    public_name: Mapped[str] = mapped_column("db_name", String(length=32))


mapper_registry = TypeRegistry()


@auto_resolve(
    sqlalchemy_model=MapperParent,
    type_registry=mapper_registry,
)
@strawberry.type
class MapperParentSummary:
    """
    Проекция MapperParentSummary для проверки результата.
    """

    id: int


@auto_resolve(
    sqlalchemy_model=MapperChild,
    type_registry=mapper_registry,
)
@strawberry.type
class MapperChildType:
    """
    Проекция MapperChildType для проверки результата.
    """

    if TYPE_CHECKING:
        _MapperParent_name: str

    id: int
    parent: Annotated[
        MapperParentSummary,
        join(
            table_name="test_graphsql_mapper_parent",
            relationship_attr="parent",
        ),
    ]
    detail_label: Annotated[
        str | None,
        join(
            table_name="test_graphsql_mapper_detail",
            relationship_attr="detail",
            flatten="label",
        ),
    ] = None

    @strawberry.field
    @depends_on_parent(MapperParent.name)
    def root_name(self) -> str:
        """
        Прочитать имя корневого объекта.
        """

        return self._MapperParent_name


@auto_resolve(
    sqlalchemy_model=MapperChild,
    type_registry=mapper_registry,
)
@strawberry.type
class AlternativeChildProjection:
    """
    Проекция AlternativeChildProjection для проверки результата.
    """

    value: str


@auto_resolve(
    sqlalchemy_model=MapperParent,
    type_registry=mapper_registry,
)
@strawberry.type
class MapperParentType:
    """
    Проекция MapperParentType для проверки результата.
    """

    if TYPE_CHECKING:
        _children_value: list[str]

    id: int
    children: Annotated[
        list[MapperChildType],
        join(
            table_name="test_graphsql_mapper_child",
            relationship_attr="children",
        ),
    ]

    @strawberry.field
    @depends_on("children.value")
    def child_values(self) -> str:
        """
        Собрать значения дочерних записей.
        """

        return ",".join(self._children_value)

    @strawberry.field
    def projected_flag(self) -> bool | None:
        """
        Прочитать дополнительную проекцию.
        """

        return getattr(self, "_projected_flag", None)


@auto_resolve(
    sqlalchemy_model=MapperAliased,
    type_registry=mapper_registry,
)
@strawberry.type
class MapperAliasedType:
    """
    Проекция MapperAliasedType для проверки результата.
    """

    id: int
    display_name: Annotated[str, column(name="db_name")]


@dataclass
class FieldNode:
    """
    Поле тестового дерева выбора.
    """

    name: str
    selections: list[FieldNode]
    alias: str | None = None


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


@pytest.fixture
def session() -> Iterator[Session]:
    """
    Создать сессию для проверки выборки.
    """

    engine = create_engine(url="sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(bind=engine) as session:
        parent = MapperParent(
            id=1,
            name="parent",
        )
        parent.children = [
            MapperChild(
                id=10,
                value="first",
            ),
            MapperChild(
                id=11,
                value="second",
            ),
        ]
        parent.children[0].detail = MapperDetail(
            id=100,
            label="first-detail",
        )
        parent.children[1].detail = MapperDetail(
            id=101,
            label="second-detail",
        )
        session.add(parent)
        session.add(
            MapperAliased(
                id=1,
                public_name="mapped",
            )
        )
        session.commit()
        yield session


class AsyncSessionAdapter:
    """
    Тестовый объект AsyncSessionAdapter для проверки результата.
    """

    def __init__(
        self,
        session: Session,
    ) -> None:
        """
        Подготовить состояние тестового объекта.
        """

        self.session = session

    async def execute(
        self,
        statement: Any,
    ) -> Any:
        """
        Выполнить запрос через тестовую сессию.
        """

        return self.session.execute(statement)


async def test_path_mapper_uses_declared_projection_and_stops_at_selected_cycle(
    session: Session,
) -> None:
    """
    Проверить выбор проекции и остановку на цикле.
    """

    graph_sql = GraphSQL.from_info(
        info=_info(
            FieldNode(
                name="children",
                selections=[
                    FieldNode(
                        name="id",
                        selections=[],
                    ),
                    FieldNode(
                        name="root_name",
                        selections=[],
                    ),
                    FieldNode(
                        name="parent",
                        selections=[
                            FieldNode(
                                name="id",
                                selections=[],
                            )
                        ],
                    ),
                ],
            )
        ),
        root_type=MapperParentType,
        type_registry=mapper_registry,
    )

    result = await graph_sql.fetch_all(AsyncSessionAdapter(session))

    assert isinstance(result[0].children[0], MapperChildType)
    assert not isinstance(result[0].children[0], AlternativeChildProjection)
    assert isinstance(result[0].children[0].parent, MapperParentSummary)
    resolve_name = cast(Callable[[], str], result[0].children[0].root_name)
    assert resolve_name() == "parent"


async def test_path_mapper_converts_database_column_alias(
    session: Session,
) -> None:
    """
    Проверить преобразование переименованного столбца.
    """

    graph_sql = GraphSQL.from_info(
        info=_info(
            FieldNode(
                name="display_name",
                selections=[],
            )
        ),
        root_type=MapperAliasedType,
        type_registry=mapper_registry,
    )

    result = await graph_sql.fetch_all(AsyncSessionAdapter(session))

    assert result[0].display_name == "mapped"


async def test_hidden_relationship_dependency(
    session: Session,
) -> None:
    """
    Проверить зависимость от скрытой связи.
    """

    graph_sql = GraphSQL.from_info(
        info=_info(
            FieldNode(
                name="child_values",
                selections=[],
            )
        ),
        root_type=MapperParentType,
        type_registry=mapper_registry,
    )

    result = await graph_sql.fetch_all(AsyncSessionAdapter(session))

    assert result[0].child_values() == "first,second"


async def test_path_mapper_merges_relationship_selections_from_graphql_aliases(
    session: Session,
) -> None:
    """
    Проверить объединение полей под разными псевдонимами.
    """

    graph_sql = GraphSQL.from_info(
        info=_info(
            FieldNode(
                name="children",
                selections=[
                    FieldNode(
                        name="id",
                        selections=[],
                    )
                ],
                alias="childIds",
            ),
            FieldNode(
                name="children",
                selections=[
                    FieldNode(
                        name="root_name",
                        selections=[],
                    )
                ],
                alias="childNames",
            ),
        ),
        root_type=MapperParentType,
        type_registry=mapper_registry,
    )

    result = await graph_sql.fetch_all(AsyncSessionAdapter(session))

    assert result[0].children[0].id == 10
    resolve_name = cast(Callable[[], str], result[0].children[0].root_name)
    assert resolve_name() == "parent"


async def test_nested_flatten_maps_from_path_loader_without_expanding_roots(
    session: Session,
) -> None:
    """
    Проверить вложенную проекцию без дублей корня.
    """

    graph_sql = GraphSQL.from_info(
        info=_info(
            FieldNode(
                name="children",
                selections=[
                    FieldNode(
                        name="id",
                        selections=[],
                    ),
                    FieldNode(
                        name="detail_label",
                        selections=[],
                    ),
                ],
            )
        ),
        root_type=MapperParentType,
        type_registry=mapper_registry,
    )

    result = await graph_sql.fetch_all(AsyncSessionAdapter(session))

    assert len(result) == 1
    assert [
        child.detail_label
        for child in result[0].children
    ] == [
        "first-detail",
        "second-detail",
    ]  # fmt: skip


async def test_projected_rows_use_one_pass(
    session: Session,
) -> None:
    """
    Проверить чтение проекций за один проход.
    """

    graph_sql = GraphSQL.from_info(
        info=_info(
            FieldNode(
                name="id",
                selections=[],
            ),
            FieldNode(
                name="projected_flag",
                selections=[],
            ),
        ),
        root_type=MapperParentType,
        type_registry=mapper_registry,
    )
    graph_sql = graph_sql.add_extra_field(
        field_name="projected_flag",
        expression=literal(True),
    )
    parent = session.get(MapperParent, 1)

    class Row:
        """
        Тестовый объект Row для проверки результата.
        """

        def __init__(self) -> None:
            """
            Подготовить состояние тестового объекта.
            """

            self._mapping = {"__graphsql_extra__projected_flag": True}

        def __getitem__(
            self,
            index: int,
        ) -> MapperParent:
            """
            Вернуть значение по индексу.
            """

            if index != 0 or parent is None:
                raise IndexError(index)
            return parent

    class StreamingResult:
        """
        Тестовый объект StreamingResult для проверки результата.
        """

        def __iter__(self) -> Iterator[Row]:
            """
            Перебрать строки результата.
            """

            yield Row()

        def all(self) -> list[Any]:
            """
            Прервать тест при попытке загрузить весь результат.
            """

            raise AssertionError(
                "result rows must not be duplicated with all()"
            )

    class StreamingSession:
        """
        Тестовый объект StreamingSession для проверки результата.
        """

        async def execute(
            self,
            _statement: Any,
        ) -> StreamingResult:
            """
            Выполнить запрос через тестовую сессию.
            """

            return StreamingResult()

    result = await graph_sql.fetch_all(StreamingSession())

    assert result[0].projected_flag is True
    assert result[0]._projected_flag is True


def test_compiled_result_mapper_is_public() -> None:
    """
    Проверить доступность преобразователя из пакета.
    """

    assert CompiledResultMapper.__name__ == "CompiledResultMapper"


def test_compiled_result_mapper_fails_when_orm_inspection_fails(
    session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Проверить обработку ошибки инспекции модели.
    """

    graph_sql = GraphSQL.from_info(
        info=_info(
            FieldNode(
                name="id",
                selections=[],
            )
        ),
        root_type=MapperParentType,
        type_registry=mapper_registry,
    )
    parent = session.get(MapperParent, 1)
    monkeypatch.setattr(
        "graphsql.converters.sa_inspect",
        lambda _object: (
            _
            for _ in ()
        ).throw(
            RuntimeError("inspection failed")
        ),
    )  # fmt: skip

    with pytest.raises(ConversionError, match="Cannot inspect ORM object"):
        graph_sql.result_mapper.map_object(orm_obj=parent)


def test_mapper_rejects_parent_outside_query_path() -> None:
    """
    Проверить отказ при отсутствии родителя в пути.
    """

    with pytest.raises(ConversionError, match="depends on parent MapperParent"):
        GraphSQL.from_info(
            info=_info(
                FieldNode(
                    name="root_name",
                    selections=[],
                )
            ),
            root_type=MapperChildType,
            type_registry=mapper_registry,
        )


async def test_graphsql_stream_maps_bounded_partitions(
    session: Session,
) -> None:
    """
    Проверить ограничение размера порций потока.
    """

    graph_sql = GraphSQL.from_info(
        info=_info(
            FieldNode(
                name="id",
                selections=[],
            )
        ),
        root_type=MapperParentType,
        type_registry=mapper_registry,
    )
    loaded = session.get(MapperParent, 1)
    assert loaded is not None
    parent: MapperParent = loaded

    class ScalarResult:
        """
        Тестовый объект ScalarResult для проверки результата.
        """

        async def partitions(
            self,
            size: int,
        ) -> AsyncIterator[list[MapperParent]]:
            """
            Разбить результат на порции.
            """

            assert size == 1
            yield [parent]

    class StreamResult:
        """
        Тестовый объект StreamResult для проверки результата.
        """

        closed = False

        def scalars(self) -> ScalarResult:
            """
            Перейти к объектам результата.
            """

            return ScalarResult()

        async def close(self) -> None:
            """
            Отметить закрытие курсора.
            """

            self.closed = True

    stream_result = StreamResult()

    class StreamingSession:
        """
        Тестовый объект StreamingSession для проверки результата.
        """

        async def stream(
            self,
            statement: Any,
        ) -> StreamResult:
            """
            Вернуть поток тестовых данных.
            """

            assert statement.get_execution_options()["yield_per"] == 1
            return stream_result

    result = [
        item
        async for item in graph_sql.stream(StreamingSession(), partition_size=1)
    ]

    assert [
        item.id
        for item in result
    ] == [1]  # fmt: skip
    assert stream_result.closed is True


async def test_graphsql_stream_closes_cursor_when_consumer_stops_early(
    session: Session,
) -> None:
    """
    Проверить закрытие курсора при раннем выходе.
    """

    graph_sql = GraphSQL.from_info(
        info=_info(
            FieldNode(
                name="id",
                selections=[],
            )
        ),
        root_type=MapperParentType,
        type_registry=mapper_registry,
    )
    loaded = session.get(MapperParent, 1)
    assert loaded is not None
    parent: MapperParent = loaded

    class ScalarResult:
        """
        Тестовый объект ScalarResult для проверки результата.
        """

        async def partitions(
            self,
            _size: int,
        ) -> AsyncIterator[list[MapperParent]]:
            """
            Разбить результат на порции.
            """

            yield [parent]
            yield [parent]

    class StreamResult:
        """
        Тестовый объект StreamResult для проверки результата.
        """

        closed = False

        def scalars(self) -> ScalarResult:
            """
            Перейти к объектам результата.
            """

            return ScalarResult()

        async def close(self) -> None:
            """
            Отметить закрытие курсора.
            """

            self.closed = True

    stream_result = StreamResult()

    class StreamingSession:
        """
        Тестовый объект StreamingSession для проверки результата.
        """

        async def stream(
            self,
            _statement: Any,
        ) -> StreamResult:
            """
            Вернуть поток тестовых данных.
            """

            return stream_result

    stream = graph_sql.stream(StreamingSession(), partition_size=1)
    first = await anext(stream)
    assert isinstance(stream, AsyncGenerator)
    await stream.aclose()

    assert first.id == 1
    assert stream_result.closed is True
