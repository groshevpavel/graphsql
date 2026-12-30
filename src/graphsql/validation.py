"""Startup validation for GraphSQL schema mappings."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import inspect as sa_inspect

from .exceptions import ConfigurationError
from .logger import get_logger
from .registry import TypeRegistry, registry
from .types import FieldMetadata


logger = get_logger(__name__)


@dataclass(
    frozen=True,
    slots=True,
)
class ValidationResult:
    """
    A diagnostic for a specific schema field.
    """

    type_name: str
    field_name: str
    error_type: str
    message: str
    suggestion: str | None = None


class SchemaValidator:
    """
    Validate Strawberry projections against their SQLAlchemy models at startup.
    """

    def __init__(
        self,
        type_registry: TypeRegistry | None = None,
    ) -> None:
        """
        Initialize the collections of errors and warnings.
        """

        self.registry = type_registry or registry
        self.errors: list[ValidationResult] = []
        self.warnings: list[ValidationResult] = []

    def validate(
        self,
        raise_on_error: bool = True,
        strict: bool = True,
        verbose: bool = True,
    ) -> bool:
        """
        Validate registered types and freeze the registry on success.

        Strict mode treats warnings as errors. Set raise_on_error=False to
        return False on failure and inspect the collected errors.
        """

        self.errors = []
        self.warnings = []

        registered_types = self.registry.get_registered_types()
        logger.info(f"Checking {len(registered_types)} types")

        for st_type in registered_types:
            self._validate_type(
                st_type=st_type,
                verbose=verbose,
            )

        try:
            self.registry.compile()
        except ConfigurationError as exc:
            self.errors.append(
                ValidationResult(
                    type_name="*",
                    field_name="*",
                    error_type="schema_compilation",
                    message=str(exc),
                    suggestion="Fix the mappings before freezing the registry",
                )
            )

        if strict:
            self.errors.extend(self.warnings)

        if self.errors:
            error_msg = self._format_errors()
            logger.error(f"Schema validation failed: {len(self.errors)} errors")
            if raise_on_error:
                raise ConfigurationError(error_msg)
            return False

        self.registry.freeze()
        logger.info(f"Validated {len(registered_types)} types")

        return True

    def _validate_type(
        self,
        st_type: type[Any],
        verbose: bool = True,
    ) -> None:
        """
        Check the model and field mappings of a single type.
        """

        type_name = st_type.__name__

        sa_model = self.registry.get_sqlalchemy_model(strawberry_type=st_type)
        if not sa_model:
            self.errors.append(
                ValidationResult(
                    type_name=type_name,
                    field_name="*",
                    error_type="missing_model",
                    message=f"No SQLAlchemy model for {type_name}",
                    suggestion="Use @auto_resolve(sqlalchemy_model=Model)",
                )
            )
            return

        logger.info(f"[{type_name}] Validating against {sa_model.__name__}")

        try:
            mapper = sa_inspect(subject=sa_model)
            if not mapper:
                raise ValueError("No mapper")
        except Exception as e:
            self.errors.append(
                ValidationResult(
                    type_name=type_name,
                    field_name="*",
                    error_type="invalid_model",
                    message=f"Cannot inspect {sa_model.__name__}: {e}",
                    suggestion="Check SQLAlchemy model definition",
                )
            )
            return

        sa_columns = {
            col.name
            for col in mapper.columns
        }  # fmt: skip
        sa_relationships = {
            rel.key
            for rel in mapper.relationships
        }  # fmt: skip

        if verbose:
            logger.debug(
                f"[{type_name}] Available columns: {sorted(sa_columns)}"
            )
            logger.debug(f"[{type_name}] Relationships: {sa_relationships}")

        for field_meta in self.registry.get_fields(strawberry_type=st_type):
            self._validate_field(
                type_name=type_name,
                sa_model=sa_model,
                sa_columns=sa_columns,
                sa_relationships=sa_relationships,
                field_meta=field_meta,
                verbose=verbose,
            )

    def _validate_field(
        self,
        type_name: str,
        sa_model: type[Any],
        sa_columns: set[str],
        sa_relationships: set[str],
        field_meta: FieldMetadata,
        verbose: bool = True,
    ) -> None:
        """
        Check the columns and relationships referenced by a field.
        """

        field_name = field_meta.name

        if verbose:
            logger.debug(
                f"[{type_name}.{field_name}] Validating: "
                f"sql_col={field_meta.sqlalchemy_column}, "
                f"join_table={field_meta.join_table}, "
                f"rel_attr={field_meta.relationship_attr}, "
                f"is_manual={field_meta.is_manual_field}, "
                f"flatten={field_meta.flatten_column}"
            )

        # Validate direct dependencies before manual-field mapping shortcuts.
        for dependency in field_meta.depends_on:
            if "." not in dependency and dependency not in sa_columns:
                self.errors.append(
                    ValidationResult(
                        type_name=type_name,
                        field_name=field_name,
                        error_type="missing_dependency",
                        message=f"Dependency '{dependency}' not found",
                        suggestion=f"Check @depends_on('{dependency}')",
                    )
                )
                logger.error(f"[{field_name}] Missing dependency: {dependency}")

        # Skip manual fields without sqlalchemy_column
        if field_meta.is_manual_field and not field_meta.sqlalchemy_column:
            logger.debug(f"[{field_name}] Manual field with no column")
            return

        if field_meta.flatten_column:
            self._validate_flatten_field(
                type_name=type_name,
                field_name=field_name,
                field_meta=field_meta,
                parent_model=sa_model,
                parent_relationships=sa_relationships,
            )
            return

        # Validate column
        if field_meta.sqlalchemy_column:
            if field_meta.sqlalchemy_column not in sa_columns:
                error = ValidationResult(
                    type_name=type_name,
                    field_name=field_name,
                    error_type="missing_column",
                    message=f"Unknown column {field_meta.sqlalchemy_column!r}",
                    suggestion=f"Columns: {sorted(sa_columns)[:10]}",
                )
                self.errors.append(error)
                logger.error(f"[{type_name}.{field_name}] {error.message}")

                similar = [
                    c
                    for c in sa_columns
                    if field_meta.sqlalchemy_column in c
                    or c in field_meta.sqlalchemy_column
                ]
                if similar:
                    logger.info(
                        f"[{type_name}.{field_name}] Did you mean: {similar}?"
                    )
            else:
                logger.debug(f"[{field_name}] Column found")

        # Validate relationship
        if field_meta.relationship_attr:
            if field_meta.relationship_attr not in sa_relationships:
                error = ValidationResult(
                    type_name=type_name,
                    field_name=field_name,
                    error_type="missing_relationship",
                    message=f"Missing link {field_meta.relationship_attr!r}",
                    suggestion=f"Available: {', '.join(sa_relationships)}"
                    if sa_relationships
                    else "No relations defined",
                )
                self.errors.append(error)
                logger.error(f"[{type_name}.{field_name}] {error.message}")

                if field_meta.relationship_attr in sa_columns:
                    logger.info(
                        f"[{field_name}] The chosen attribute "
                        f"exists as COLUMN but used as RELATIONSHIP. "
                        f"Remove join() marker or use Annotated[..., column()]"
                    )
            else:
                logger.debug(f"[{field_name}] Relationship found")

    def _validate_flatten_field(
        self,
        type_name: str,
        field_name: str,
        field_meta: FieldMetadata,
        parent_model: type[Any],
        parent_relationships: set[str],
    ) -> None:
        """
        Validate a scalar projection from a related model.
        """

        logger.debug(
            f"[{type_name}.{field_name}] Validating flatten configuration"
        )

        # Check relationship_attr exists in parent
        rel_attr = field_meta.relationship_attr
        if rel_attr not in parent_relationships:
            self.errors.append(
                ValidationResult(
                    type_name=type_name,
                    field_name=field_name,
                    error_type="missing_flatten_relationship",
                    message=f"Missing relationship {rel_attr!r} for flatten",
                    suggestion=f"Relationships: {parent_relationships}",
                )
            )
            logger.error(
                f"[{type_name}.{field_name}] Missing relationship for flatten"
            )
            return

        # Inspect the relationship even without a dedicated
        # Strawberry type for the related SQLAlchemy model.
        related_model = None
        relationship = getattr(parent_model, rel_attr, None)
        if relationship is not None:
            mapper = getattr(
                getattr(relationship, "property", None), "mapper", None
            )
            related_model = getattr(mapper, "class_", None)

        if not related_model and field_meta.join_table:
            for sa_model in self.registry.get_sqlalchemy_models():
                if (
                    getattr(sa_model, "__tablename__", None)
                    == field_meta.join_table
                ):
                    related_model = sa_model
                    break

        if not related_model:
            self.errors.append(
                ValidationResult(
                    type_name=type_name,
                    field_name=field_name,
                    error_type="missing_flatten_table",
                    message=f"Unknown table {field_meta.join_table!r}",
                    suggestion="Check join_table parameter",
                )
            )
            logger.error(
                f"[{field_name}] Missing table {field_meta.join_table}"
            )
            return

        # Validate column exists in related model
        try:
            related_mapper = sa_inspect(subject=related_model)
            related_columns = {
                col.name
                for col in related_mapper.columns
            }  # fmt: skip

            if field_meta.flatten_column not in related_columns:
                self.errors.append(
                    ValidationResult(
                        type_name=type_name,
                        field_name=field_name,
                        error_type="invalid_flatten_column",
                        message=f"Unknown column {field_meta.flatten_column!r}",
                        suggestion=f"Columns: {sorted(related_columns)[:10]}",
                    )
                )
                logger.error(
                    f"[{type_name}.{field_name}] Invalid flatten column"
                )
            else:
                logger.info(
                    f"[{field_name}] Flatten {rel_attr} to "
                    f"{related_model.__name__}.{field_meta.flatten_column}"
                )

        except Exception as e:
            self.errors.append(
                ValidationResult(
                    type_name=type_name,
                    field_name=field_name,
                    error_type="flatten_inspect_error",
                    message=f"Cannot inspect {related_model.__name__}: {e}",
                    suggestion="Check SQLAlchemy model",
                )
            )

    def _format_errors(self) -> str:
        """
        Format the validation failures and suggested fixes.
        """

        lines = [
            f"GraphSQL Validation Failed ({len(self.errors)} errors):",
            "=" * 50,
            "",
            "HINT: If field is a relationship, ensure you used:",
            "  field: Annotated[Type, join(relationship_attr=...)]",
            "",
            "If field is a column, ensure you used:",
            '  field: Annotated[type, column("column_name")]',
            "",
            "For flatten fields:",
            '  field: Annotated[str, join("table", "link", flatten="name")]',
            "",
        ]

        for err in self.errors:
            lines.append(f"[{err.type_name}.{err.field_name}] {err.error_type}")
            lines.append(f"  {err.message}")
            if err.suggestion:
                lines.append(f"  -> {err.suggestion}")
            lines.append("")

        return "\n".join(lines)


def validate_schema(
    raise_on_error: bool = True,
    strict: bool = True,
    verbose: bool = True,
    type_registry: TypeRegistry | None = None,
) -> bool:
    """
    Validate the registered mappings and freeze the registry on success.

    Call this after registering all projections and before serving requests.
    """

    validator = SchemaValidator(type_registry=type_registry)

    return validator.validate(
        raise_on_error=raise_on_error,
        strict=strict,
        verbose=verbose,
    )
