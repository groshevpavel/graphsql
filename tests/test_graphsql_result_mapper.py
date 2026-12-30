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
    Base class for the SQLAlchemy test models.
    """

    pass


class MapperParent(Base):
    """
    A root model for testing result conversion.
    """

    __tablename__ = "test_graphsql_mapper_parent"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(length=32))
    children: Mapped[list[MapperChild]] = relationship(back_populates="parent")


class MapperChild(Base):
    """
    A child model with a reference back to its parent.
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
    A related detail model for nested scalar projections.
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
    A model whose mapped attribute differs from its column name.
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
    A compact projection of the parent reached through a child.
    """

    id: int


@auto_resolve(
    sqlalchemy_model=MapperChild,
    type_registry=mapper_registry,
)
@strawberry.type
class MapperChildType:
    """
    A child projection that reads a value from its parent.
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
        Read the root object's name from its loaded dependency.
        """

        return self._MapperParent_name


@auto_resolve(
    sqlalchemy_model=MapperChild,
    type_registry=mapper_registry,
)
@strawberry.type
class AlternativeChildProjection:
    """
    An alternative projection of the same child model.
    """

    value: str


@auto_resolve(
    sqlalchemy_model=MapperParent,
    type_registry=mapper_registry,
)
@strawberry.type
class MapperParentType:
    """
    A root projection with children and computed fields.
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
        Join the values loaded for all children.
        """

        return ",".join(self._children_value)

    @strawberry.field
    def projected_flag(self) -> bool | None:
        """
        Read the flag supplied by an extra SQL projection.
        """

        return getattr(self, "_projected_flag", None)


@auto_resolve(
    sqlalchemy_model=MapperAliased,
    type_registry=mapper_registry,
)
@strawberry.type
class MapperAliasedType:
    """
    A projection bound to an aliased column.
    """

    id: int
    display_name: Annotated[str, column(name="db_name")]


@dataclass
class FieldNode:
    """
    One field in a test selection tree.
    """

    name: str
    selections: list[FieldNode]
    alias: str | None = None


def _info(*fields: FieldNode) -> Info:
    """
    Build a resolver context for the selected fields.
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
    Create a session with the rows needed by the test.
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
    Expose asynchronous execution over the mapper test session.
    """

    def __init__(
        self,
        session: Session,
    ) -> None:
        """
        Initialize the test object's state.
        """

        self.session = session

    async def execute(
        self,
        statement: Any,
    ) -> Any:
        """
        Execute the statement through the test session.
        """

        return self.session.execute(statement)


async def test_path_mapper_uses_declared_projection_and_stops_at_selected_cycle(
    session: Session,
) -> None:
    """
    Use the declared projection and stop at the end of the selected cycle.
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
    Map an aliased database column to the selected field.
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
    Load a related value needed only by a resolver.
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
    Combine selections from aliases of the same relationship.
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
    Map a nested scalar projection without duplicating root objects.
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
    Consume rows with extra projections in a single pass.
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
        A result row with an extra projected column.
        """

        def __init__(self) -> None:
            """
            Initialize the test object's state.
            """

            self._mapping = {"__graphsql_extra__projected_flag": True}

        def __getitem__(
            self,
            index: int,
        ) -> MapperParent:
            """
            Return the value at the requested index.
            """

            if index != 0 or parent is None:
                raise IndexError(index)
            return parent

    class StreamingResult:
        """
        A result that supports iteration and rejects eager materialization.
        """

        def __iter__(self) -> Iterator[Row]:
            """
            Yield the rows of the test result.
            """

            yield Row()

        def all(self) -> list[Any]:
            """
            Fail if the mapper attempts to materialize the entire result.
            """

            raise AssertionError(
                "result rows must not be duplicated with all()"
            )

    class StreamingSession:
        """
        A session that returns a streaming test result.
        """

        async def execute(
            self,
            _statement: Any,
        ) -> StreamingResult:
            """
            Execute the statement through the test session.
            """

            return StreamingResult()

    result = await graph_sql.fetch_all(StreamingSession())

    assert result[0].projected_flag is True
    assert result[0]._projected_flag is True


def test_compiled_result_mapper_is_public() -> None:
    """
    Verify that clients can import the compiled result mapper.
    """

    assert CompiledResultMapper.__name__ == "CompiledResultMapper"


def test_compiled_result_mapper_fails_when_orm_inspection_fails(
    session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Report conversion failures when ORM inspection fails.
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
    Reject a dependency on an ancestor outside the selected path.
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
    Convert a stream in bounded partitions.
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
        An asynchronous iterator over batches of ORM objects.
        """

        async def partitions(
            self,
            size: int,
        ) -> AsyncIterator[list[MapperParent]]:
            """
            Yield the result in batches of the requested size.
            """

            assert size == 1
            yield [parent]

    class StreamResult:
        """
        A streaming result that exposes a scalar iterator.
        """

        closed = False

        def scalars(self) -> ScalarResult:
            """
            Return the scalar view of the result.
            """

            return ScalarResult()

        async def close(self) -> None:
            """
            Record that the cursor was closed.
            """

            self.closed = True

    stream_result = StreamResult()

    class StreamingSession:
        """
        A session that returns a streaming test result.
        """

        async def stream(
            self,
            statement: Any,
        ) -> StreamResult:
            """
            Return the test result stream.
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
    Close the cursor when the consumer stops before exhausting the stream.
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
        An asynchronous iterator over batches of ORM objects.
        """

        async def partitions(
            self,
            _size: int,
        ) -> AsyncIterator[list[MapperParent]]:
            """
            Yield the result in batches of the requested size.
            """

            yield [parent]
            yield [parent]

    class StreamResult:
        """
        A streaming result that exposes a scalar iterator.
        """

        closed = False

        def scalars(self) -> ScalarResult:
            """
            Return the scalar view of the result.
            """

            return ScalarResult()

        async def close(self) -> None:
            """
            Record that the cursor was closed.
            """

            self.closed = True

    stream_result = StreamResult()

    class StreamingSession:
        """
        A session that returns a streaming test result.
        """

        async def stream(
            self,
            _statement: Any,
        ) -> StreamResult:
            """
            Return the test result stream.
            """

            return stream_result

    stream = graph_sql.stream(StreamingSession(), partition_size=1)
    first = await anext(stream)
    assert isinstance(stream, AsyncGenerator)
    await stream.aclose()

    assert first.id == 1
    assert stream_result.closed is True
