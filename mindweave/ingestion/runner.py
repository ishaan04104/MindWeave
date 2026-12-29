"""Dispatch an uploaded file to the right parser and validate its signature."""

from __future__ import annotations

from pathlib import Path

from mindweave.ingestion.csv_file import parse_csv
from mindweave.ingestion.pdf import parse_pdf
from mindweave.ingestion.types import (
    ParseLimits,
    ParseResult,
    SourceType,
    UnsupportedFileTypeError,
)
from mindweave.ingestion.workbook import parse_xlsx

SUPPORTED_SUFFIXES: dict[str, SourceType] = {
    ".xlsx": SourceType.XLSX,
    ".csv": SourceType.CSV,
    ".pdf": SourceType.PDF,
}

MEDIA_TYPES: dict[SourceType, str] = {
    SourceType.XLSX: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    SourceType.CSV: "text/csv",
    SourceType.PDF: "application/pdf",
}


def source_type_for_filename(filename: str) -> SourceType:
    suffix = Path(filename).suffix.lower()
    source_type = SUPPORTED_SUFFIXES.get(suffix)
    if source_type is None:
        msg = "Unsupported file type. Upload a .xlsx workbook, a .csv file or a .pdf document"
        raise UnsupportedFileTypeError(msg)
    return source_type


def verify_content_signature(source_type: SourceType, head: bytes) -> None:
    """Check that the first bytes of the upload match its declared extension."""
    if source_type == SourceType.XLSX:
        if not head.startswith(b"PK"):
            raise UnsupportedFileTypeError(
                "File content is not a valid .xlsx workbook (expected a ZIP container)"
            )
    elif source_type == SourceType.PDF:
        if not head.startswith(b"%PDF-"):
            raise UnsupportedFileTypeError("File content is not a valid PDF document")
    elif source_type == SourceType.CSV and b"\x00" in head:
        raise UnsupportedFileTypeError("File content does not look like CSV text")


def parse_file(
    source_type: SourceType,
    path: Path,
    *,
    table_name: str,
    limits: ParseLimits,
) -> ParseResult:
    if source_type == SourceType.XLSX:
        return parse_xlsx(path, limits=limits)
    if source_type == SourceType.CSV:
        return parse_csv(path, table_name=table_name, limits=limits)
    if source_type == SourceType.PDF:
        return parse_pdf(path, limits=limits)
    raise UnsupportedFileTypeError(f"Unsupported source type: {source_type}")  # pragma: no cover
