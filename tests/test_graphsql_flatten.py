from typing import Annotated

import strawberry

from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from graphsql import TypeRegistry, join
from graphsql.types import FieldMetadata
from graphsql.validation import SchemaValidator


class Base(DeclarativeBase):
    """
    Основа тестовых моделей SQLAlchemy.
    """

    pass


class Parent(Base):
    """
    Модель Parent для проверки выборки.
    """

    __tablename__ = "test_parent"

    id: Mapped[int] = mapped_column(primary_key=True)
    child: Mapped["Child | None"] = relationship(
        back_populates="parent",
        uselist=False,
    )


class Child(Base):
    """
    Модель Child для проверки выборки.
    """

    __tablename__ = "test_child"

    id: Mapped[int] = mapped_column(primary_key=True)
    parent_id: Mapped[int] = mapped_column(ForeignKey(column="test_parent.id"))
    value: Mapped[str | None] = mapped_column(String(length=32))
    parent: Mapped[Parent] = relationship(back_populates="child")


def test_compiled_flatten_resolves_related_model_from_relationship() -> None:
    """
    Проверить поиск модели по связи.
    """

    @strawberry.type
    class ParentProjection:
        """
        Проекция ParentProjection для проверки выборки.
        """

        id: int
        child_value: Annotated[
            str | None,
            join(
                table_name="test_child",
                relationship_attr="child",
                flatten="value",
            ),
        ] = None

    local_registry = TypeRegistry()
    local_registry.register(
        strawberry_type=ParentProjection,
        sqlalchemy_model=Parent,
    )

    binding = local_registry.get_binding(
        strawberry_type=ParentProjection
    ).get_field(field_name="child_value")

    assert binding.target_sqlalchemy_model is Child
    assert binding.metadata.flatten_column == "value"


def test_validate_flatten_field_without_registered_related_type() -> None:
    """
    Проверить проекцию без регистрации связанного типа.
    """

    validator = SchemaValidator()
    field_meta = FieldMetadata(
        name="child_value",
        join_table="test_child",
        relationship_attr="child",
        flatten_column="value",
    )

    validator._validate_flatten_field(
        type_name="ParentType",
        field_name="child_value",
        field_meta=field_meta,
        parent_model=Parent,
        parent_relationships={"child"},
    )

    assert validator.errors == []
