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
    Привязка поля к столбцу модели.
    """

    column_name: str | None = None

    def __repr__(self) -> str:
        """
        Показать имя столбца.
        """

        return f"ColumnMarker(column={self.column_name})"


@dataclass(
    frozen=True,
    slots=True,
)
class JoinMarker:
    """
    Описание связи или скалярной проекции.
    """

    table_name: str | None = None
    relationship_attr: str | None = None
    is_list: bool | None = None
    secondary_table: str | None = None
    flatten: str | None = None

    def __repr__(self) -> str:
        """
        Показать параметры связи.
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
    Указать имя столбца для аннотации поля.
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
    Указать связь модели и параметры загрузки.
    """

    return JoinMarker(
        table_name=table_name,
        relationship_attr=relationship_attr,
        secondary_table=secondary,
        is_list=is_list,
        flatten=flatten,
    )
