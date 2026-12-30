from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Annotated, Any, cast

import pytest
import strawberry

from sqlalchemy import ForeignKey, Integer, String, create_engine, event
from sqlalchemy.exc import InvalidRequestError
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    Session,
    mapped_column,
    relationship,
)
from strawberry.types import Info

from graphsql import GraphSQL, auto_resolve, depends_on, depends_on_parent, join


class Base(DeclarativeBase):
    """
    Base class for the SQLAlchemy test models.
    """

    pass


class N1Parent(Base):
    """
    A parent with multiple children and a related detail record.
    """

    __tablename__ = "test_graphsql_n1_parent"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(length=32), nullable=False)
    children: Mapped[list[N1Child]] = relationship(back_populates="parent")
    detail: Mapped[N1Detail | None] = relationship(
        back_populates="parent",
        uselist=False,
    )


class N1Child(Base):
    """
    A child with its own collection of grandchildren.
    """

    __tablename__ = "test_graphsql_n1_child"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    parent_id: Mapped[int] = mapped_column(
        ForeignKey(column="test_graphsql_n1_parent.id")
    )
    value: Mapped[str] = mapped_column(String(length=32), nullable=False)
    parent: Mapped[N1Parent] = relationship(back_populates="children")
    grandchildren: Mapped[list[N1Grandchild]] = relationship(
        back_populates="child"
    )


class N1Grandchild(Base):
    """
    A nested model used to measure query counts across levels.
    """

    __tablename__ = "test_graphsql_n1_grandchild"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    child_id: Mapped[int] = mapped_column(
        ForeignKey(column="test_graphsql_n1_child.id")
    )
    value: Mapped[str] = mapped_column(String(length=32), nullable=False)
    child: Mapped[N1Child] = relationship(back_populates="grandchildren")


class N1Detail(Base):
    """
    A related record that supplies a hidden dependency.
    """

    __tablename__ = "test_graphsql_n1_detail"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    parent_id: Mapped[int] = mapped_column(
        ForeignKey(column="test_graphsql_n1_parent.id")
    )
    label: Mapped[str] = mapped_column(String(length=32), nullable=False)
    parent: Mapped[N1Parent] = relationship(back_populates="detail")


@auto_resolve(sqlalchemy_model=N1Grandchild)
@strawberry.type
class N1GrandchildType:
    """
    A nested projection whose resolver reads ancestor values.
    """

    id: int
    value: str
    _N1Parent_name: strawberry.Private[str | None] = None
    _N1Child_value: strawberry.Private[str | None] = None

    @strawberry.field
    @depends_on_parent(N1Parent.name)
    @depends_on_parent(N1Child.value)
    def lineage_label(self) -> str:
        """
        Build a label from the loaded ancestor values.
        """

        return f"{self._N1Parent_name}:{self._N1Child_value}:{self.value}"


@auto_resolve(sqlalchemy_model=N1Child)
@strawberry.type
class N1ChildType:
    """
    A projection of a child and its grandchildren.
    """

    id: int
    value: str
    grandchildren: Annotated[
        list[N1GrandchildType],
        join(
            table_name="test_graphsql_n1_grandchild",
            relationship_attr="grandchildren",
            is_list=True,
        ),
    ]


@auto_resolve(sqlalchemy_model=N1Detail)
@strawberry.type
class N1DetailType:
    """
    A projection of the related detail record.
    """

    id: int
    label: str


@auto_resolve(sqlalchemy_model=N1Parent)
@strawberry.type
class N1ParentType:
    """
    The root projection for measuring relationship loads.
    """

    id: int
    name: str
    children: Annotated[
        list[N1ChildType],
        join(
            table_name="test_graphsql_n1_child",
            relationship_attr="children",
            is_list=True,
        ),
    ]


@auto_resolve(sqlalchemy_model=N1Parent)
@strawberry.type
class N1ParentWithDottedDependencyType:
    """
    A root projection with a dependency on a related column.
    """

    id: int

    @strawberry.field
    @depends_on("detail.label")
    def detail_label(self) -> str | None:
        """
        Read the label from the loaded detail record.
        """

        return getattr(self, "_detail_label", None)


@dataclass
class FieldNode:
    """
    One field in a test selection tree.
    """

    name: str
    selections: list[FieldNode]
    type_condition: object | None = None


class AsyncSessionAdapter:
    """
    Expose asynchronous execution over a synchronous test session.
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
        stmt: Any,
    ) -> Any:
        """
        Execute the statement through the test session.
        """

        return self.session.execute(stmt)


@pytest.fixture
def session() -> Iterator[Session]:
    """
    Create a session with the rows needed by the test.
    """

    engine = create_engine(
        url="sqlite+pysqlite:///:memory:",
        future=True,
    )
    Base.metadata.create_all(engine)

    with Session(bind=engine) as db:
        for parent_id in range(1, 4):
            parent = N1Parent(
                id=parent_id,
                name=f"parent-{parent_id}",
            )
            db.add(parent)
            db.add(
                N1Detail(
                    id=parent_id,
                    parent=parent,
                    label=f"detail-{parent_id}",
                )
            )
            for child_idx in range(1, 3):
                child_id = parent_id * 10 + child_idx
                child = N1Child(
                    id=child_id,
                    parent=parent,
                    value=f"child-{child_id}",
                )
                db.add(child)
                for grandchild_idx in range(1, 3):
                    grandchild_id = child_id * 10 + grandchild_idx
                    db.add(
                        N1Grandchild(
                            id=grandchild_id,
                            child=child,
                            value=f"grandchild-{grandchild_id}",
                        )
                    )
        db.commit()
        yield db


@contextmanager
def count_selects(session: Session) -> Iterator[list[str]]:
    """
    Record SELECT statements so the test can count database reads.
    """

    statements: list[str] = []

    def before_cursor_execute(
        _conn: Any,
        _cursor: Any,
        statement: str,
        _parameters: Any,
        _context: Any,
        _executemany: bool,
    ) -> None:
        """
        Record a SELECT statement before execution.
        """

        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    event.listen(session.bind, "before_cursor_execute", before_cursor_execute)
    try:
        yield statements
    finally:
        event.remove(
            session.bind, "before_cursor_execute", before_cursor_execute
        )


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


async def test_one_to_many_relationship_uses_batched_selectinload(
    session: Session,
) -> None:
    """
    Load a collection in a single batch for all parents.
    """

    graph_sql = GraphSQL.from_info(
        info=_info(
            FieldNode(
                name="id",
                selections=[],
            ),
            FieldNode(
                name="name",
                selections=[],
            ),
            FieldNode(
                name="children",
                selections=[
                    FieldNode(
                        name="id",
                        selections=[],
                    ),
                    FieldNode(
                        name="value",
                        selections=[],
                    ),
                ],
            ),
        ),
        root_type=N1ParentType,
    )

    with count_selects(session) as statements:
        result = await graph_sql.fetch_all(AsyncSessionAdapter(session))

    assert len(result) == 3
    assert [
        len(parent.children)
        for parent in result
    ] == [2, 2, 2]  # fmt: skip
    assert len(statements) == 2


async def test_nested_relationships_use_one_query_per_relationship_level(
    session: Session,
) -> None:
    """
    Check that each selected relationship level adds one batched query.
    """

    graph_sql = GraphSQL.from_info(
        info=_info(
            FieldNode(
                name="children",
                selections=[
                    FieldNode(
                        name="grandchildren",
                        selections=[
                            FieldNode(
                                name="id",
                                selections=[],
                            ),
                            FieldNode(
                                name="value",
                                selections=[],
                            ),
                        ],
                    )
                ],
            )
        ),
        root_type=N1ParentType,
    )

    with count_selects(session) as statements:
        result = await graph_sql.fetch_all(AsyncSessionAdapter(session))

    assert len(result) == 3
    assert [
        len(child.grandchildren)
        for parent in result
        for child in parent.children
    ] == [2, 2, 2, 2, 2, 2]
    assert len(statements) == 3


async def test_unrequested_relationship_does_not_issue_additional_queries(
    session: Session,
) -> None:
    """
    Avoid extra queries for relationships omitted from the selection.
    """

    graph_sql = GraphSQL.from_info(
        info=_info(
            FieldNode(
                name="id",
                selections=[],
            )
        ),
        root_type=N1ParentType,
    )

    with count_selects(session) as statements:
        result = await graph_sql.fetch_all(AsyncSessionAdapter(session))

    assert len(result) == 3
    assert [
        parent.children
        for parent in result
    ] == [[], [], []]  # fmt: skip
    assert len(statements) == 1


def test_raiseload_blocks_unrequested_relationship_lazy_load(
    session: Session,
) -> None:
    """
    Block lazy access to a relationship that the query did not request.
    """

    graph_sql = GraphSQL.from_info(
        info=_info(
            FieldNode(
                name="id",
                selections=[],
            )
        ),
        root_type=N1ParentType,
    )
    parent = session.execute(graph_sql.statement()).scalars().first()

    assert parent is not None
    with pytest.raises(InvalidRequestError):
        _ = parent.children


async def test_dotted_depends_on_loads_related_dependency_without_n_plus_one(
    session: Session,
) -> None:
    """
    Batch a resolver's related column dependency across all parents.
    """

    graph_sql = GraphSQL.from_info(
        info=_info(
            FieldNode(
                name="detail_label",
                selections=[],
            )
        ),
        root_type=N1ParentWithDottedDependencyType,
    )

    with count_selects(session) as statements:
        result = await graph_sql.fetch_all(AsyncSessionAdapter(session))

    assert [
        parent.detail_label()
        for parent in result
    ] == [
        "detail-1",
        "detail-2",
        "detail-3",
    ]  # fmt: skip
    assert len(statements) == 2


async def test_parent_values_without_extra_queries(
    session: Session,
) -> None:
    """
    Read ancestor values without issuing additional queries.
    """

    graph_sql = GraphSQL.from_info(
        info=_info(
            FieldNode(
                name="children",
                selections=[
                    FieldNode(
                        name="grandchildren",
                        selections=[
                            FieldNode(
                                name="value",
                                selections=[],
                            ),
                            FieldNode(
                                name="lineage_label",
                                selections=[],
                            ),
                        ],
                    )
                ],
            )
        ),
        root_type=N1ParentType,
    )

    with count_selects(session) as statements:
        result = await graph_sql.fetch_all(AsyncSessionAdapter(session))

    labels = [
        grandchild.lineage_label()
        for parent in result
        for child in parent.children
        for grandchild in child.grandchildren
    ]
    assert labels[:2] == [
        "parent-1:child-11:grandchild-111",
        "parent-1:child-11:grandchild-112",
    ]
    assert len(labels) == 12
    assert len(statements) == 3


def test_depends_on_parent_accepts_string_columns_with_explicit_model() -> None:
    """
    Accept column names when the dependency specifies its parent model.
    """

    def resolver() -> None:
        """
        Provide a test resolver for dependency declarations.
        """

        return None

    decorated = depends_on_parent(
        "name",
        model=N1Parent,
        alias="parent",
    )(resolver)

    dependency = vars(decorated)["_depends_on_parent"][0]
    assert dependency.model is N1Parent
    assert dependency.columns == ("name",)
    assert dependency.alias == "parent"


def test_depends_on_parent_rejects_strings_without_model() -> None:
    """
    Reject ancestor column names without a model.
    """

    with pytest.raises(Exception, match="requires model"):
        depends_on_parent("name")


def test_depends_on_parent_rejects_mixed_models_in_one_decorator() -> None:
    """
    Reject columns from different models in a single dependency declaration.
    """

    with pytest.raises(Exception, match="expected columns from N1Parent"):
        depends_on_parent(N1Parent.name, N1Child.value)
