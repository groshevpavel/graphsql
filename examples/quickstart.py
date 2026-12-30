"""Run a GraphQL query against a small in-memory library."""

import json
import asyncio

from typing import Annotated, Any

import strawberry

from sqlalchemy import ForeignKey, event, insert
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from strawberry.types import Info

from graphsql import (
    GraphSQL,
    TypeRegistry,
    auto_resolve,
    depends_on,
    join,
    validate_schema,
)


class Base(DeclarativeBase):
    """
    Base class for the SQLAlchemy models in the example.
    """

    pass


class Author(Base):
    """
    An author who can have multiple books.
    """

    __tablename__ = "authors"

    id: Mapped[int] = mapped_column(primary_key=True)
    full_name: Mapped[str]


class Book(Base):
    """
    A book with a page count and a reference to its author.
    """

    __tablename__ = "books"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str]
    pages: Mapped[int]
    author_id: Mapped[int] = mapped_column(ForeignKey(column="authors.id"))
    author: Mapped[Author] = relationship()


registry = TypeRegistry()


@auto_resolve(
    sqlalchemy_model=Author,
    type_registry=registry,
)
@strawberry.type
class Writer:
    """
    The author's public name in the catalogue.
    """

    full_name: str


@auto_resolve(
    sqlalchemy_model=Book,
    type_registry=registry,
)
@strawberry.type
class Publication:
    """
    The fields a reader can request for a book.
    """

    id: int
    title: str
    author: Annotated[Writer, join(relationship_attr="author")]
    _pages: strawberry.Private[int] = 0

    @strawberry.field
    @depends_on("pages")
    def reading_hours(self) -> int:
        """
        Estimate reading time at 30 pages per hour, rounded up to whole hours.
        """

        return (self._pages + 29) // 30


@strawberry.type
class Query:
    """
    The root query for the book catalogue.
    """

    @strawberry.field
    async def books(
        self,
        info: Info,
    ) -> list[Publication]:
        """
        Read one page of books in a dedicated database session.
        """

        graph = GraphSQL.from_info(
            info=info,
            root_type=Publication,
            type_registry=registry,
        ).validate()
        graph = graph.apply_pagination(limit=10)
        graph = graph.transform_result(
            transform=lambda stmt: stmt.order_by(Book.id)
        )
        async with AsyncSession(bind=info.context["engine"]) as session:
            return await graph.fetch_all(session)


validate_schema(type_registry=registry)
schema = strawberry.Schema(query=Query)
QUERY = "{ books { id title author { fullName } readingHours } }"


async def run(query: str = QUERY) -> tuple[dict[str, Any], list[str]]:
    """
    Run a query against an in-memory database and return its data and SQL.
    """

    engine = create_async_engine(url="sqlite+aiosqlite://")
    statements: list[str] = []

    @event.listens_for(engine.sync_engine, "before_cursor_execute")
    def record(
        _conn: Any,
        _cursor: Any,
        statement: str,
        *_args: Any,
    ) -> None:
        """
        Record each SELECT statement without its parameter values.
        """

        if statement.startswith("SELECT"):
            statements.append(" ".join(statement.split()))

    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await conn.execute(
                insert(Author), [{"id": 1, "full_name": "Ada Bell"}]
            )
            await conn.execute(
                insert(Book),
                [
                    {
                        "id": 1,
                        "title": "Low Tide",
                        "pages": 120,
                        "author_id": 1,
                    },
                    {
                        "id": 2,
                        "title": "Night Ferry",
                        "pages": 185,
                        "author_id": 1,
                    },
                ],
            )
        result = await schema.execute(query, context_value={"engine": engine})
        if result.errors or result.data is None:
            raise RuntimeError(result.errors)
        return result.data, statements
    finally:
        await engine.dispose()


if __name__ == "__main__":
    data, sql = asyncio.run(run())
    print(json.dumps(data, indent=2))
    print(*sql, sep="\n")
