from typing import Annotated

import strawberry

from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from graphsql import TypeRegistry, join
from graphsql.types import FieldMetadata
from graphsql.validation import SchemaValidator


class Base(DeclarativeBase):
    """
    Base class for the SQLAlchemy test models.
    """

    pass


class Parent(Base):
    """
    A parent model with a scalar relationship.
    """

    __tablename__ = "test_parent"

    id: Mapped[int] = mapped_column(primary_key=True)
    child: Mapped["Child | None"] = relationship(
        back_populates="parent",
        uselist=False,
    )


class Child(Base):
    """
    A related model that supplies the projected value.
    """

    __tablename__ = "test_child"

    id: Mapped[int] = mapped_column(primary_key=True)
    parent_id: Mapped[int] = mapped_column(ForeignKey(column="test_parent.id"))
    value: Mapped[str | None] = mapped_column(String(length=32))
    parent: Mapped[Parent] = relationship(back_populates="child")


def test_compiled_flatten_resolves_related_model_from_relationship() -> None:
    """
    Resolve the target of a scalar projection from the ORM relationship.
    """

    @strawberry.type
    class ParentProjection:
        """
        A projection that exposes a related column as a scalar.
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
    Validate a flattened column without registering a separate related type.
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
