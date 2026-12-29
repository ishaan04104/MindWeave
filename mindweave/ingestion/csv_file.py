"""CSV parser with local type inference.

Text is decoded as UTF-8 (with BOM) and falls back to Windows-1252 for legacy
exports. Type inference preserves identifier-like text: leading zeros and long
digit strings stay strings instead of being turned into numbers.
"""

from __future__ import annotations

import csv
import io
from pathlib import Path

from mindweave.ingestion.profile import build_column
from mindweave.ingestion.tabular import (
    ERROR_VALUES,
    clean_cell,
    row_is_blank,
    safe_table_name,
    sanitize_headers,
)
from mindweave.ingestion.types import (
    CellValue,
    IngestError,
    LimitExceededError,
    ParsedColumn,
    ParsedTable,
    ParseLimits,
    ParseResult,
    RejectedRow,
    TableKind,
)


def parse_csv(path: Path, *, table_name: str, limits: ParseLimits) -> ParseResult:
    data = path.read_bytes()
    if b"\x00" in data:
        raise IngestError("Unable to parse CSV: the file contains binary data")

    warnings: list[str] = []
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", errors="replace")
        warnings.append("File was not valid UTF-8; decoded as Windows-1252")

    if not text.strip():
        raise IngestError("CSV file is empty")

    sample = text[:8192]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel

    reader = csv.reader(io.StringIO(text, newline=""), dialect)
    headers: list[str] | None = None
    raw_columns: list[list[CellValue]] = []
    rejected: list[RejectedRow] = []
    accepted_rows = 0
    data_rows_seen = 0

    for row_number, row in enumerate(reader, start=1):
        if headers is None:
            cleaned_header = [clean_cell(cell) for cell in row]
            if row_is_blank(cleaned_header):
                continue
            headers, header_warnings = sanitize_headers(cleaned_header)
            warnings.extend(header_warnings)
            if not headers:
                headers = None
                continue
            if len(headers) > limits.max_columns:
                raise LimitExceededError(
                    f"CSV has {len(headers)} columns; the limit is {limits.max_columns}"
                )
            raw_columns = [[] for _ in headers]
            continue

        if row_is_blank(row):
            continue
        data_rows_seen += 1
        if data_rows_seen > limits.max_rows:
            raise LimitExceededError(f"CSV exceeds the {limits.max_rows} row limit")

        width = len(headers)
        if any(clean_cell(row[i]) is not None for i in range(width, len(row))):
            rejected.append(RejectedRow(row_number, "contains data beyond the header columns"))
            continue

        row_values: list[CellValue] = []
        reject_reason: str | None = None
        for column_index, header in enumerate(headers):
            raw = row[column_index] if column_index < len(row) else None
            cleaned = clean_cell(raw)
            if isinstance(cleaned, str) and cleaned in ERROR_VALUES:
                reject_reason = f"cell error {cleaned} in column '{header}'"
                break
            row_values.append(cleaned)

        if reject_reason is not None:
            rejected.append(RejectedRow(row_number, reject_reason))
            continue

        for column_index, value in enumerate(row_values):
            raw_columns[column_index].append(value)
        accepted_rows += 1

    if headers is None:
        raise IngestError("CSV file is empty")
    if accepted_rows == 0:
        suffix = f" ({len(rejected)} row(s) rejected)" if rejected else ""
        raise IngestError(f"CSV file contains no data rows{suffix}")

    columns: list[ParsedColumn] = [
        build_column(header, index, raw_columns[index], parse_strings=True)
        for index, header in enumerate(headers)
    ]
    if rejected:
        warnings.append(f"{len(rejected)} row(s) rejected")

    return ParseResult(
        tables=[
            ParsedTable(
                name=safe_table_name(table_name, fallback="data"),
                kind=TableKind.DATA,
                columns=columns,
                row_count=accepted_rows,
                rejected_rows=rejected,
                warnings=warnings,
            )
        ]
    )
