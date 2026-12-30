"""GraphSQL exception hierarchy with detailed error messages."""

from __future__ import annotations

from typing import Any


class GraphSQLError(Exception):
    """
    Базовое исключение с контекстом операции.
    """

    def __init__(
        self,
        message: str,
        context: dict[str, Any] | None = None,
    ) -> None:
        """
        Сохранить описание и контекст ошибки.
        """

        super().__init__(message)
        self.message = message
        self.context = context or {}

    def __str__(self) -> str:
        """
        Добавить контекст к сообщению при его наличии.
        """

        if self.context:
            return f"{self.message} (context: {self.context})"

        return self.message


class GraphQLMappingError(GraphSQLError):
    """
    Ошибка сопоставления поля схемы и модели.
    """

    def __init__(
        self,
        message: str,
        field_name: str | None = None,
        type_name: str | None = None,
        context: dict[str, Any] | None = None,
    ) -> None:
        """
        Записать сведения о привязке поля.
        """

        super().__init__(message, context)
        self.field_name = field_name
        self.type_name = type_name


class RecursionDepthError(GraphSQLError):
    """
    Превышение допустимой глубины.
    """

    def __init__(
        self,
        message: str,
        max_depth: int | None = None,
    ) -> None:
        """
        Сохранить сведения о глубине запроса.
        """

        super().__init__(message)
        self.max_depth = max_depth


class QueryLimitError(GraphSQLError):
    """
    Превышение лимита запроса.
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
        Указать имя лимита и фактическую нагрузку.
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
    Ошибка настройки привязок.
    """

    pass


class ValidationError(GraphSQLError):
    """
    Ошибка проверки схемы.
    """

    def __init__(
        self,
        message: str,
        errors: list[dict[str, Any]] | None = None,
    ) -> None:
        """
        Сохранить результат проверки.
        """

        super().__init__(message)
        self.errors = errors or []


class ConversionError(GraphSQLError):
    """
    Ошибка преобразования результата.
    """

    def __init__(
        self,
        message: str,
        strawberry_type: str | None = None,
        missing_fields: list[str] | None = None,
    ) -> None:
        """
        Указать причину ошибки преобразования.
        """

        super().__init__(message)
        self.strawberry_type = strawberry_type
        self.missing_fields = missing_fields or []
