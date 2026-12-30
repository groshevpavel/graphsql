"""GraphSQL exception hierarchy with detailed error messages."""

from __future__ import annotations

from typing import Any


class GraphSQLError(Exception):
    """
    Base exception for GraphSQL errors with optional operation context.
    """

    def __init__(
        self,
        message: str,
        context: dict[str, Any] | None = None,
    ) -> None:
        """
        Store the error message and its context.
        """

        super().__init__(message)
        self.message = message
        self.context = context or {}

    def __str__(self) -> str:
        """
        Append the operation context to the message when available.
        """

        if self.context:
            return f"{self.message} (context: {self.context})"

        return self.message


class GraphQLMappingError(GraphSQLError):
    """
    A GraphQL field could not be mapped to its model.
    """

    def __init__(
        self,
        message: str,
        field_name: str | None = None,
        type_name: str | None = None,
        context: dict[str, Any] | None = None,
    ) -> None:
        """
        Record the field and the details of the failed mapping.
        """

        super().__init__(message, context)
        self.field_name = field_name
        self.type_name = type_name


class RecursionDepthError(GraphSQLError):
    """
    The selection exceeds the configured depth limit.
    """

    def __init__(
        self,
        message: str,
        max_depth: int | None = None,
    ) -> None:
        """
        Record the selection depth and the allowed maximum.
        """

        super().__init__(message)
        self.max_depth = max_depth


class QueryLimitError(GraphSQLError):
    """
    The request exceeds a configured query limit.
    """

    def __init__(
        self,
        message: str,
        *,
        limit_name: str,
        limit: int,
        actual: int,
    ) -> None:
        """
        Record the limit name, its maximum and the measured cost.
        """

        super().__init__(
            message,
            context={
                "limit_name": limit_name,
                "limit": limit,
                "actual": actual,
            },
        )
        self.limit_name = limit_name
        self.limit = limit
        self.actual = actual


class ConfigurationError(GraphSQLError):
    """
    The model or field mapping is invalid.
    """

    pass


class ValidationError(GraphSQLError):
    """
    The schema failed validation.
    """

    def __init__(
        self,
        message: str,
        errors: list[dict[str, Any]] | None = None,
    ) -> None:
        """
        Store the validation details.
        """

        super().__init__(message)
        self.errors = errors or []


class ConversionError(GraphSQLError):
    """
    A query result could not be converted to the requested type.
    """

    def __init__(
        self,
        message: str,
        strawberry_type: str | None = None,
        missing_fields: list[str] | None = None,
    ) -> None:
        """
        Record the cause of the conversion failure.
        """

        super().__init__(message)
        self.strawberry_type = strawberry_type
        self.missing_fields = missing_fields or []
