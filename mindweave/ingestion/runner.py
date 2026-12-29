"""Dispatch an uploaded file to the right parser and validate its signature."""

from __future__ import annotations

from pathlib import Path

from mindweave.ingestion.csv_file import parse_csv
from mindweave.ingestion.docx_file import parse_docx
from mindweave.ingestion.pdf import parse_pdf
from mindweave.ingestion.sqlite_file import parse_sqlite, parse_text_document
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
    ".docx": SourceType.DOCX,
    ".sqlite": SourceType.SQLITE,
    ".db": SourceType.SQLITE,
    ".txt": SourceType.TXT,
    ".md": SourceType.TXT,
}

MEDIA_TYPES: dict[SourceType, str] = {
    SourceType.XLSX: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    SourceType.CSV: "text/csv",
    SourceType.PDF: "application/pdf",
    SourceType.DOCX: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    SourceType.SQLITE: "application/x-sqlite3",
    SourceType.TXT: "text/plain",
}


def source_type_for_filename(filename: str) -> SourceType:
    suffix = Path(filename).suffix.lower()
    source_type = SUPPORTED_SUFFIXES.get(suffix)
    if source_type is None:
        msg = (
            "Unsupported file type. Upload a .xlsx workbook, .csv file, .pdf document, "
            ".docx Word doc, .sqlite/.db SQL database, or .txt/.md text file"
        )
        raise UnsupportedFileTypeError(msg)
    return source_type


def verify_content_signature(source_type: SourceType, head: bytes) -> None:
    """Check that the first bytes of the upload match its declared extension."""
    if source_type in {SourceType.XLSX, SourceType.DOCX}:
        if not head.startswith(b"PK"):
            raise UnsupportedFileTypeError(
                f"File content is not a valid .{source_type.value} file (expected a ZIP container)"
            )
    elif source_type == SourceType.PDF:
        if not head.startswith(b"%PDF-"):
            raise UnsupportedFileTypeError("File content is not a valid PDF document")
    elif source_type == SourceType.SQLITE:
        if not head.startswith(b"SQLite format 3\x00"):
            raise UnsupportedFileTypeError("File content is not a valid SQLite 3 database")
    elif source_type in {SourceType.CSV, SourceType.TXT} and b"\x00" in head:
        raise UnsupportedFileTypeError("File content does not look like plain text")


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
    if source_type == SourceType.DOCX:
        return parse_docx(path, limits=limits)
    if source_type == SourceType.SQLITE:
        return parse_sqlite(path, limits=limits)
    if source_type == SourceType.TXT:
        return parse_text_document(path, limits=limits)
    raise UnsupportedFileTypeError(f"Unsupported source type: {source_type}")  # pragma: no cover
