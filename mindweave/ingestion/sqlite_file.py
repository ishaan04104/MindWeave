"""Read-only SQLite database (.sqlite / .db) table extractor.

Opens the uploaded database strictly in read-only URI mode, reads user tables
(excluding ``sqlite_*`` internals) within configured row/column/table limits,
and produces typed ``TableKind.DATA`` tables ready for schema graph discovery,
Pandas analytics and DuckDB SQL parity.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from mindweave.ingestion.profile import build_column
from mindweave.ingestion.tabular import sanitize_headers
from mindweave.ingestion.types import (
    CellValue,
    IngestError,
    LimitExceededError,
    ParsedColumn,
    ParsedTable,
    ParseLimits,
    ParseResult,
    TableKind,
)


def _quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def parse_sqlite(path: Path, *, limits: ParseLimits) -> ParseResult:
    uri = f"file:{path.resolve()}?mode=ro&immutable=1"
    try:
        conn = sqlite3.connect(uri, uri=True)
    except sqlite3.Error as exc:
        raise IngestError("Unable to open SQLite database file") from exc

    tables: list[ParsedTable] = []
    warnings: list[str] = []
    try:
        conn.execute("PRAGMA query_only = ON")
        table_names = [
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
            if isinstance(row[0], str)
        ]
        if not table_names:
            raise IngestError("SQLite database contains no user tables")
        if len(table_names) > limits.max_sheets:
            raise LimitExceededError(
                f"SQLite database has {len(table_names)} tables; limit is {limits.max_sheets}"
            )

        for name in table_names:
            cursor = conn.execute(f"SELECT * FROM {_quote_ident(name)}")
            raw_headers = [desc[0] for desc in (cursor.description or [])]
            if not raw_headers:
                warnings.append(f"Skipped empty-schema table '{name}'")
                continue
            if len(raw_headers) > limits.max_columns:
                raise LimitExceededError(
                    f"Table '{name}' has {len(raw_headers)} columns; limit is {limits.max_columns}"
                )
            rows = cursor.fetchmany(limits.max_rows + 1)
            if len(rows) > limits.max_rows:
                raise LimitExceededError(
                    f"Table '{name}' exceeds the maximum of {limits.max_rows} rows"
                )
            headers, header_warnings = sanitize_headers(raw_headers)
            col_values: list[list[CellValue]] = [[] for _ in headers]
            for row in rows:
                for col_idx, val in enumerate(row):
                    if isinstance(val, (bytes, bytearray)):
                        col_values[col_idx].append(f"<binary {len(val)} bytes>")
                    elif isinstance(val, (int, float, bool, str)) or val is None:
                        col_values[col_idx].append(val)
                    else:
                        col_values[col_idx].append(str(val))
            columns: list[ParsedColumn] = [
                build_column(headers[idx], idx, col_values[idx], parse_strings=False)
                for idx in range(len(headers))
            ]
            tables.append(
                ParsedTable(
                    name=name[:120],
                    kind=TableKind.DATA,
                    columns=columns,
                    row_count=len(rows),
                    rejected_rows=[],
                    warnings=header_warnings,
                )
            )
    except sqlite3.Error as exc:
        raise IngestError(f"Failed to read SQLite database: {exc}") from exc
    finally:
        conn.close()

    if not tables:
        raise IngestError("SQLite database contains no readable tables")
    return ParseResult(tables=tables, warnings=warnings)


def parse_text_document(path: Path, *, limits: ParseLimits) -> ParseResult:
    """Parse plain text or Markdown documents into section-like rows."""
    try:
        raw = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise IngestError("Unable to read text document") from exc
    normalised = raw.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalised:
        raise IngestError("Text document is empty")
    chunks = [part.strip() for part in normalised.split("\n---\n") if part.strip()]
    if len(chunks) > limits.max_pdf_pages:
        raise LimitExceededError(
            f"Text document has {len(chunks)} sections; limit is {limits.max_pdf_pages}"
        )
    raw_columns: list[list[CellValue]] = [
        [idx for idx in range(1, len(chunks) + 1)],
        list(chunks),
        [len(text) for text in chunks],
    ]
    headers = ["page_number", "text", "char_count"]
    columns: list[ParsedColumn] = [
        build_column(header, idx, raw_columns[idx], parse_strings=False)
        for idx, header in enumerate(headers)
    ]
    table = ParsedTable(
        name="pages",
        kind=TableKind.DOCUMENT,
        columns=columns,
        row_count=len(chunks),
        rejected_rows=[],
        warnings=[],
    )
    return ParseResult(tables=[table], warnings=[], page_count=len(chunks))
