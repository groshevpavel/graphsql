"""Field markers for GraphQL type annotations.

Provides Annotated-compatible markers for declarative field configuration.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(
    frozen=True,
    slots=True,
)
class ColumnMarker:
    """
    A field annotation that identifies a mapped column.
    """

    column_name: str | None = None

    def __repr__(self) -> str:
        """
        Show the configured column name.
        """

        return f"ColumnMarker(column={self.column_name})"


@dataclass(
    frozen=True,
    slots=True,
)
class JoinMarker:
    """
    A field annotation for a relationship or one of its scalar values.
    """

    table_name: str | None = None
    relationship_attr: str | None = None
    is_list: bool | None = None
    secondary_table: str | None = None
    flatten: str | None = None

    def __repr__(self) -> str:
        """
        Show the relationship settings and optional scalar projection.
        """

        parts = [
            f"table={self.table_name}",
            f"rel={self.relationship_attr}",
            f"list={self.is_list}",
        ]
        if self.flatten:
            parts.append(f"flatten={self.flatten}")

        return f"JoinMarker({', '.join(parts)})"


# Factory functions for use in Annotated[..., marker()]


def column(name: str | None = None) -> ColumnMarker:
    """
    Mark an annotated field as a column, optionally overriding its name.
    """

    return ColumnMarker(column_name=name)


def join(
    table_name: str | None = None,
    relationship_attr: str | None = None,
    *,
    secondary: str | None = None,
    is_list: bool | None = None,
    flatten: str | None = None,
) -> JoinMarker:
    """
    Map an annotated field to a SQLAlchemy relationship.

    Use relationship_attr to select the model attribute. Set flatten to the name
    of a column on a related object to expose a single scalar value.
    """

    return JoinMarker(
        table_name=table_name,
        relationship_attr=relationship_attr,
        secondary_table=secondary,
        is_list=is_list,
        flatten=flatten,
    )
