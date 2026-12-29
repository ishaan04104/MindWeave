"""Shared types for the ingestion pipeline.

This module is deliberately free of FastAPI/SQLAlchemy imports so parsers and
profilers can be unit-tested in isolation.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any

# A cell value after parsing/coercion. ``Decimal`` is used for DECIMAL columns so
# financial amounts keep exact precision in Parquet.
CellValue = int | float | bool | str | date | datetime | Decimal | None


class SourceType(enum.StrEnum):
    XLSX = "xlsx"
    CSV = "csv"
    PDF = "pdf"
    DOCX = "docx"
    SQLITE = "sqlite"
    TXT = "txt"


class ColumnType(enum.StrEnum):
    INTEGER = "integer"
    DECIMAL = "decimal"
    BOOLEAN = "boolean"
    DATE = "date"
    DATETIME = "datetime"
    STRING = "string"
    MIXED = "mixed"
    EMPTY = "empty"


class Sensitivity(enum.StrEnum):
    NONE = "none"
    SENSITIVE = "sensitive"
    NEEDS_REVIEW = "needs_review"


class TableKind(enum.StrEnum):
    DATA = "data"
    DOCUMENT = "document"


class IngestError(Exception):
    """Expected ingestion failure recorded on the version (safe to show to users)."""


class UnsupportedFileTypeError(IngestError):
    """The file extension or its content signature is not accepted."""


class EmptyFileError(IngestError):
    """The uploaded file contains zero bytes."""


class FileTooLargeError(IngestError):
    """The upload exceeds the configured byte limit."""


class LimitExceededError(IngestError):
    """The file exceeds a parser resource limit (sheets, rows, columns, pages)."""


@dataclass(frozen=True, slots=True)
class ParseLimits:
    max_sheets: int = 50
    max_rows: int = 50_000
    max_columns: int = 200
    max_pdf_pages: int = 500


@dataclass(frozen=True, slots=True)
class RejectedRow:
    """A row that could not be used; reported with its 1-based source row number."""

    row_number: int
    reason: str


@dataclass(slots=True)
class ParsedColumn:
    name: str
    ordinal: int
    inferred_type: ColumnType
    values: list[CellValue]
    nullable: bool
    null_count: int
    distinct_count: int
    is_candidate_key: bool
    role: str
    allowed_aggregations: list[str]
    stats: dict[str, Any]
    sensitivity: Sensitivity
    sensitivity_reason: str | None


@dataclass(slots=True)
class ParsedTable:
    name: str
    kind: TableKind
    columns: list[ParsedColumn]
    row_count: int
    rejected_rows: list[RejectedRow] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass(slots=True)
class ParseResult:
    tables: list[ParsedTable]
    warnings: list[str] = field(default_factory=list)
    page_count: int | None = None

    @property
    def row_count(self) -> int:
        return sum(table.row_count for table in self.tables)

    @property
    def table_count(self) -> int:
        return len(self.tables)

    @property
    def rejected_row_count(self) -> int:
        return sum(len(table.rejected_rows) for table in self.tables)

    @property
    def all_columns(self) -> list[ParsedColumn]:
        return [column for table in self.tables for column in table.columns]

    @property
    def has_sensitive(self) -> bool:
        return any(c.sensitivity == Sensitivity.SENSITIVE for c in self.all_columns)

    @property
    def has_needs_review(self) -> bool:
        return any(c.sensitivity == Sensitivity.NEEDS_REVIEW for c in self.all_columns)

    @property
    def external_processing_allowed(self) -> bool:
        """Only fully classified, non-sensitive content may leave the boundary by default."""
        return not self.has_sensitive and not self.has_needs_review
