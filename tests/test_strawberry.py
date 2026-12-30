"""Test Strawberry responses and the executed SQL."""

import gc
import weakref

from collections.abc import Iterator
from types import SimpleNamespace
from typing import TYPE_CHECKING, Annotated, Any

import pytest
import strawberry

from sqlalchemy import ForeignKey, create_engine, event
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    Session,
    mapped_column,
    relationship,
)
from strawberry.schema.config import StrawberryConfig
from strawberry.types import Info

from graphsql import (
    GraphSQL,
    TypeRegistry,
    auto_resolve,
    depends_on,
    join,
    validate_schema,
)
from graphsql.analyzers import analyze_query_plan


class Base(DeclarativeBase):
    """
    Основа тестовых моделей SQLAlchemy.
    """

    pass


class Author(Base):
    """
    Модель Author для проверки схемы.
    """

    __tablename__ = "authors"
    id: Mapped[int] = mapped_column(primary_key=True)
    full_name: Mapped[str]


class Book(Base):
    """
    Модель Book для проверки схемы.
    """

    __tablename__ = "books"
    id: Mapped[int] = mapped_column(primary_key=True)
    book_title: Mapped[str]
    isbn: Mapped[str]
    author_id: Mapped[int] = mapped_column(ForeignKey(column="authors.id"))
    written_by: Mapped[Author] = relationship()


registry = TypeRegistry()


@auto_resolve(
    sqlalchemy_model=Author,
    type_registry=registry,
)
@strawberry.type
class Writer:
    """
    Проекция Writer для проверки схемы.
    """

    full_name: str


@auto_resolve(
    sqlalchemy_model=Book,
    type_registry=registry,
)
@strawberry.type
class Publication:
    """
    Проекция Publication для проверки схемы.
    """

    if TYPE_CHECKING:
        _isbn: str

    id: int
    book_title: str | None
    written_by: Annotated[Writer, join(relationship_attr="written_by")]

    @strawberry.field(name="catalogueCode")  # type: ignore[untyped-decorator]
    @depends_on("isbn")
    def code(self) -> str:
        """
        Прочитать скрытый код книги.
        """

        return f"ISBN {self._isbn}"

    @strawberry.field
    def constant(self) -> str:
        """
        Вернуть постоянное значение без зависимостей.
        """

        return "Book"


@strawberry.type
class Query:
    """
    Проекция Query для проверки схемы.
    """

    @strawberry.field
    def books(
        self,
        info: Info,
    ) -> list[Publication]:
        """
        Выполнить запрос к каталогу и сохранить план.
        """

        graph = GraphSQL.from_info(
            info=info,
            root_type=Publication,
            type_registry=registry,
        ).validate()
        info.context["plan"] = graph.plan
        with Session(bind=info.context["engine"]) as session:
            return graph.result_mapper.map_result(
                result=session.execute(graph.statement())
            )


@pytest.fixture
def database() -> Iterator[dict[str, Any]]:
    """
    Создать каталог книг и записать выполняемые запросы.
    """

    engine = create_engine(url="sqlite://")
    Base.metadata.create_all(engine)
    with Session(bind=engine) as session:
        session.add(
            Book(
                id=1,
                book_title="Notes",
                isbn="123",
                written_by=Author(full_name="Ada"),
            )
        )
        session.commit()
    queries = []
    event.listen(
        engine, "before_cursor_execute", lambda *args: queries.append(args[2])
    )
    try:
        yield {"engine": engine, "queries": queries}
    finally:
        engine.dispose()


def test_alias_fragment_and_nested_camel_case(database: dict[str, Any]) -> None:
    """
    Проверить вложенное имя, псевдоним и фрагмент.
    """

    validate_schema(type_registry=registry)
    schema = strawberry.Schema(query=Query)
    response = schema.execute_sync(
        "{books{title:bookTitle ...WriterFields}} "
        "fragment WriterFields on Publication {writtenBy{fullName}}",
        context_value=database,
    )
    assert response.errors is None
    assert response.data == {
        "books": [{"title": "Notes", "writtenBy": {"fullName": "Ada"}}]
    }
    assert database["plan"].root.scalar_fields[0].schema_path == ("bookTitle",)
    assert database["plan"].root.scalar_fields[0].response_path == ("title",)
    assert len(database["queries"]) == 2
    assert "isbn" not in database["queries"][0]


def test_method_dependencies_and_explicit_graphql_name(
    database: dict[str, Any],
) -> None:
    """
    Проверить зависимости метода с явным именем поля.
    """

    schema = strawberry.Schema(query=Query)
    result = schema.execute_sync(
        "{books{catalogueCode constant}}", context_value=database
    )
    assert result.errors is None
    assert result.data == {
        "books": [{"catalogueCode": "ISBN 123", "constant": "Book"}]
    }
    assert "books.isbn" in database["queries"][0]
    assert "book_title" not in database["queries"][0]


def test_directives_change_the_sql_and_the_cache_key(
    database: dict[str, Any],
) -> None:
    """
    Проверить изменение SQL и ключа кеша по директиве.
    """

    schema = strawberry.Schema(query=Query)
    query = (
        "query($show:Boolean!){books{id bookTitle @include(if:$show) "
        "writtenBy @skip(if:true){fullName}}}"
    )
    plans = []
    for show in (False, True, False):
        database["queries"].clear()
        result = schema.execute_sync(
            query,
            variable_values={"show": show},
            context_value=database,
        )
        assert result.errors is None
        assert result.data == {
            "books": [{"id": 1, **({"bookTitle": "Notes"} if show else {})}]
        }
        assert len(database["queries"]) == 1
        assert ("book_title" in database["queries"][0]) is show
        plans.append(database["plan"])
    assert plans[0] is plans[2]
    assert plans[0].fingerprint != plans[1].fingerprint


def test_snake_case_schema(database: dict[str, Any]) -> None:
    """
    Проверить схему с отключённым преобразованием имён.
    """

    schema = strawberry.Schema(
        query=Query,
        config=StrawberryConfig(auto_camel_case=False),
    )
    result = schema.execute_sync(
        "{books{book_title written_by{full_name}}}", context_value=database
    )
    assert result.errors is None
    assert result.data == {
        "books": [{"book_title": "Notes", "written_by": {"full_name": "Ada"}}]
    }


def test_default_planner_releases_temporary_registries() -> None:
    """
    Проверить освобождение временного реестра после запроса.
    """

    temporary = TypeRegistry()
    temporary.register(
        strawberry_type=Writer,
        sqlalchemy_model=Author,
    )
    analyze_query_plan(
        info=SimpleNamespace(selected_fields=[]),
        root_type=Writer,
        type_registry=temporary,
    )
    ref = weakref.ref(temporary)
    del temporary
    gc.collect()
    assert ref() is None
