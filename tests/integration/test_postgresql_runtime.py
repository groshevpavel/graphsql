from __future__ import annotations

import os
import time

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from types import SimpleNamespace
from typing import TYPE_CHECKING, Annotated, Any, cast
from uuid import uuid4

import pytest
import strawberry

from sqlalchemy import ForeignKey, Integer, String, create_engine, inspect
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    Session,
    mapped_column,
    relationship,
)
from strawberry.types import Info

from graphsql import GraphSQL, TypeRegistry, auto_resolve, depends_on, join


pytestmark = pytest.mark.integration


class Base(DeclarativeBase):
    """
    Base class for the SQLAlchemy test models.
    """

    pass


class PgAccount(Base):
    """
    An account with related entries and account details.
    """

    __tablename__ = "library_account"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(length=32), nullable=False)
    secret: Mapped[str] = mapped_column(String(length=32), nullable=False)
    detail: Mapped[PgDetail | None] = relationship(
        back_populates="account",
        uselist=False,
    )
    entries: Mapped[list[PgEntry]] = relationship(back_populates="account")


class PgDetail(Base):
    """
    Details associated with a PostgreSQL test account.
    """

    __tablename__ = "library_detail"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(
        ForeignKey(column="library_account.id"),
        unique=True,
        nullable=False,
    )
    label: Mapped[str] = mapped_column(String(length=32), nullable=False)
    account: Mapped[PgAccount] = relationship(back_populates="detail")


class PgEntry(Base):
    """
    An entry belonging to a test account.
    """

    __tablename__ = "library_entry"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(
        ForeignKey(column="library_account.id"),
        index=True,
        nullable=False,
    )
    kind: Mapped[str] = mapped_column(
        String(length=16),
        index=True,
        nullable=False,
    )
    payload: Mapped[str] = mapped_column(String(length=32), nullable=False)
    secret: Mapped[str] = mapped_column(String(length=32), nullable=False)
    account: Mapped[PgAccount] = relationship(back_populates="entries")


postgres_registry = TypeRegistry()


@auto_resolve(
    sqlalchemy_model=PgEntry,
    type_registry=postgres_registry,
)
@strawberry.type
class PgEntryType:
    """
    An entry projection with a computed payload field.
    """

    if TYPE_CHECKING:
        _payload: str

    id: int

    @strawberry.field
    @depends_on("payload")
    def display_payload(self) -> str:
        """
        Read the payload loaded for this resolver.
        """

        return self._payload


@auto_resolve(
    sqlalchemy_model=PgAccount,
    type_registry=postgres_registry,
)
@strawberry.type
class PgAccountType:
    """
    An account projection for testing SQL execution on PostgreSQL.
    """

    if TYPE_CHECKING:
        _name: str

    id: int
    detail_label: Annotated[
        str | None,
        join(
            table_name="library_detail",
            relationship_attr="detail",
            flatten="label",
        ),
    ] = None
    entries: Annotated[
        list[PgEntryType],
        join(
            table_name="library_entry",
            relationship_attr="entries",
        ),
    ]

    @strawberry.field
    @depends_on("name")
    def display_name(self) -> str:
        """
        Read the name loaded for this resolver.
        """

        return self._name


@dataclass
class FieldNode:
    """
    One field in a test selection tree.
    """

    name: str
    selections: list[FieldNode]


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


@contextmanager
def _postgres_url() -> Iterator[str]:
    """
    Read the connection URL for the disposable PostgreSQL database.
    """

    configured_url = os.environ.get("GRAPHSQL_TEST_POSTGRES_URL")
    if configured_url:
        yield configured_url
        return

    pytest.skip(
        "Set GRAPHSQL_TEST_POSTGRES_URL to a disposable PostgreSQL database"
    )


@pytest.fixture(scope="session")
def postgres_engine() -> Iterator[Engine]:
    """
    Create an isolated PostgreSQL schema and drop it after the tests.
    """

    schema_name = f"library_{uuid4().hex}"
    with _postgres_url() as url:
        engine = create_engine(
            url=url,
            pool_pre_ping=True,
            connect_args={"options": f"-csearch_path={schema_name},public"},
        )
        schema_created = False
        try:
            deadline = time.monotonic() + 30
            while True:
                try:
                    with engine.connect() as connection:
                        connection.exec_driver_sql("SELECT 1")
                    break
                except OperationalError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(0.5)
            with engine.begin() as connection:
                connection.exec_driver_sql(f'CREATE SCHEMA "{schema_name}"')
            schema_created = True
            Base.metadata.create_all(engine)
            with Session(bind=engine) as session:
                accounts = [
                    PgAccount(
                        id=1,
                        name="first",
                        secret="root-secret-1",
                    ),
                    PgAccount(
                        id=2,
                        name="second",
                        secret="root-secret-2",
                    ),
                    PgAccount(
                        id=3,
                        name="third",
                        secret="root-secret-3",
                    ),
                ]
                session.add_all(accounts)
                session.add_all(
                    [
                        PgDetail(
                            id=11,
                            account=accounts[0],
                            label="detail-first",
                        ),
                        PgDetail(
                            id=12,
                            account=accounts[1],
                            label="detail-second",
                        ),
                        PgDetail(
                            id=13,
                            account=accounts[2],
                            label="detail-third",
                        ),
                        PgEntry(
                            id=21,
                            account=accounts[0],
                            kind="match",
                            payload="payload-1",
                            secret="entry-secret-1",
                        ),
                        PgEntry(
                            id=22,
                            account=accounts[0],
                            kind="other",
                            payload="payload-2",
                            secret="entry-secret-2",
                        ),
                        PgEntry(
                            id=23,
                            account=accounts[1],
                            kind="other",
                            payload="payload-3",
                            secret="entry-secret-3",
                        ),
                        PgEntry(
                            id=24,
                            account=accounts[2],
                            kind="match",
                            payload="payload-4",
                            secret="entry-secret-4",
                        ),
                    ]
                )
                session.commit()
            yield engine
        finally:
            try:
                if schema_created:
                    with engine.begin() as connection:
                        connection.exec_driver_sql(
                            f'DROP SCHEMA IF EXISTS "{schema_name}" CASCADE'
                        )
            finally:
                engine.dispose()


def _explain_plan(
    engine: Engine,
    statement: Any,
) -> dict[str, Any]:
    """
    Run EXPLAIN ANALYZE and return the PostgreSQL execution plan.
    """

    compiled = statement.compile(engine, compile_kwargs={"literal_binds": True})
    sql = f"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) {compiled}"
    with engine.connect() as connection:
        payload = connection.exec_driver_sql(sql).scalar_one()
    return cast(dict[str, Any], payload[0]["Plan"])


def _plan_values(
    plan: Any,
    key: str,
) -> list[Any]:
    """
    Iterate over matching values in the execution plan tree.
    """

    values: list[Any] = []
    stack = [plan]
    while stack:
        current = stack.pop()
        if isinstance(current, dict):
            if key in current:
                values.append(current[key])
            stack.extend(current.values())
        elif isinstance(current, list):
            stack.extend(current)
    return values


def _by_id(
    model: type[PgAccount],
    _value: object,
) -> list[Any]:
    """
    Order the results by primary key.
    """

    return [model.id.asc()]


def test_count_excludes_selection_only_relationships_on_postgresql(
    postgres_engine: Engine,
) -> None:
    """
    Verify that count queries omit relationships used only for display.
    """

    graph_sql = GraphSQL.from_info(
        info=_info(
            FieldNode(
                name="id",
                selections=[],
            ),
            FieldNode(
                name="detail_label",
                selections=[],
            ),
            FieldNode(
                name="entries",
                selections=[
                    FieldNode(
                        name="id",
                        selections=[],
                    )
                ],
            ),
        ),
        root_type=PgAccountType,
        type_registry=postgres_registry,
    )

    with Session(bind=postgres_engine) as session:
        count = session.scalar(graph_sql.count_statement())
    plan = _explain_plan(postgres_engine, graph_sql.count_statement())

    assert count == 3
    assert set(_plan_values(plan, "Relation Name")) == {"library_account"}


async def test_flatten_runtime_and_explain_use_expected_join(
    postgres_engine: Engine,
) -> None:
    """
    Check the join used to project a scalar from a related model.
    """

    graph_sql = GraphSQL.from_info(
        info=_info(
            FieldNode(
                name="id",
                selections=[],
            ),
            FieldNode(
                name="detail_label",
                selections=[],
            ),
        ),
        root_type=PgAccountType,
        type_registry=postgres_registry,
    )

    with Session(bind=postgres_engine) as session:

        class SessionAdapter:
            """
            Expose an asynchronous interface to the PostgreSQL test session.
            """

            async def execute(
                self,
                statement: Any,
            ) -> Any:
                """
                Execute the statement through the test session.
                """

                return session.execute(statement)

        result = await graph_sql.fetch_all(SessionAdapter())
    plan = _explain_plan(postgres_engine, graph_sql.statement())

    assert {
        item.id: item.detail_label
        for item in result
    } == {
        1: "detail-first",
        2: "detail-second",
        3: "detail-third",
    }  # fmt: skip
    assert "library_detail" in _plan_values(plan, "Relation Name")


def test_selected_and_dependency_columns_are_loaded_without_secrets(
    postgres_engine: Engine,
) -> None:
    """
    Load selected fields and dependencies while keeping secret columns unloaded.
    """

    graph_sql = GraphSQL.from_info(
        info=_info(
            FieldNode(
                name="display_name",
                selections=[],
            ),
            FieldNode(
                name="entries",
                selections=[
                    FieldNode(
                        name="display_payload",
                        selections=[],
                    )
                ],
            ),
        ),
        root_type=PgAccountType,
        type_registry=postgres_registry,
    )

    with Session(bind=postgres_engine) as session:
        accounts = session.execute(graph_sql.statement()).scalars().all()
        root_state = inspect(accounts[0])
        entry_state = inspect(accounts[0].entries[0])
        mapped = graph_sql.result_mapper.map_many(orm_objects=accounts)

    assert "name" not in root_state.unloaded
    assert "secret" in root_state.unloaded
    assert "payload" not in entry_state.unloaded
    assert {"kind", "secret"} <= entry_state.unloaded
    mapped_by_id = {
        account.id: account
        for account in mapped
    }  # fmt: skip
    assert mapped_by_id[1].display_name() == "first"
    assert {
        entry.display_payload()
        for entry in mapped_by_id[1].entries
    } == {
        "payload-1",
        "payload-2",
    }  # fmt: skip


def test_exists_to_many_filter_preserves_root_pagination_and_count(
    postgres_engine: Engine,
) -> None:
    """
    Check that an EXISTS filter preserves root counts and page boundaries.
    """

    graph_sql = GraphSQL.from_info(
        info=_info(
            FieldNode(
                name="id",
                selections=[],
            )
        ),
        root_type=PgAccountType,
        type_registry=postgres_registry,
    )
    graph_sql = graph_sql.apply_where(
        where_clause=PgAccount.entries.any(PgEntry.kind == "match")
    )
    graph_sql = graph_sql.apply_order(
        order_obj=True,
        build_order_fn=_by_id,
    ).apply_pagination(limit=2)

    with Session(bind=postgres_engine) as session:
        account_ids = session.execute(graph_sql.statement()).scalars().all()
        count = session.scalar(graph_sql.count_statement())
    plan = _explain_plan(postgres_engine, graph_sql.statement())

    assert [
        account.id
        for account in account_ids
    ] == [1, 3]  # fmt: skip
    assert count == 2
    assert "library_entry" in _plan_values(plan, "Relation Name")
    assert "EXISTS" in str(graph_sql.statement()).upper()
