"""XLSX workbook parser.

Formulas and cached values are read from two read-only passes over the file:
openpyxl's ``data_only=True`` mode exposes the cached result while
``data_only=False`` exposes the formula text. A formula with no cached value is
reported per row instead of silently turning into null. Macros and external
links are never executed (openpyxl does not evaluate formulas).
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from itertools import zip_longest
from pathlib import Path
from typing import Protocol

from openpyxl import load_workbook

from mindweave.ingestion.profile import build_column
from mindweave.ingestion.tabular import (
    ERROR_VALUES,
    clean_cell,
    is_blank_cell,
    row_is_blank,
    safe_table_name,
    sanitize_headers,
)
from mindweave.ingestion.types import (
    CellValue,
    ColumnType,
    IngestError,
    LimitExceededError,
    ParsedColumn,
    ParsedTable,
    ParseLimits,
    ParseResult,
    RejectedRow,
    TableKind,
)


class _ReadOnlySheet(Protocol):
    def iter_rows(self, *, values_only: bool = ...) -> Iterable[tuple[object, ...]]: ...


def _formula_text(value: object) -> bool:
    return isinstance(value, str) and value.startswith("=")


def parse_xlsx(path: Path, *, limits: ParseLimits) -> ParseResult:
    try:
        wb_values = load_workbook(filename=str(path), read_only=True, data_only=True)
    except Exception as exc:  # openpyxl raises several unrelated exception types
        raise IngestError("Unable to open workbook: the file is not a valid .xlsx file") from exc
    try:
        wb_formulas = load_workbook(filename=str(path), read_only=True, data_only=False)
    except Exception as exc:
        wb_values.close()
        raise IngestError("Unable to open workbook: the file is not a valid .xlsx file") from exc

    try:
        sheet_names = list(wb_values.sheetnames)
        if not sheet_names:
            raise IngestError("Workbook has no sheets")
        if len(sheet_names) > limits.max_sheets:
            raise LimitExceededError(
                f"Workbook has {len(sheet_names)} sheets; the limit is {limits.max_sheets}"
            )

        tables: list[ParsedTable] = []
        for sheet_index, title in enumerate(sheet_names, start=1):
            table = _parse_sheet(
                title=title,
                sheet_index=sheet_index,
                ws_values=wb_values[title],
                ws_formulas=wb_formulas[title],
                limits=limits,
            )
            if table is not None:
                tables.append(table)

        if not tables:
            raise IngestError("Workbook contains no data rows")
        return ParseResult(tables=tables)
    finally:
        wb_values.close()
        wb_formulas.close()


def _parse_sheet(
    *,
    title: str,
    sheet_index: int,
    ws_values: _ReadOnlySheet,
    ws_formulas: _ReadOnlySheet,
    limits: ParseLimits,
) -> ParsedTable | None:
    # Both worksheets are read-only iterators; they expose the same row grid.
    values_rows: Iterator[tuple[object, ...]] = iter(ws_values.iter_rows(values_only=True))
    formula_rows: Iterator[tuple[object, ...]] = iter(ws_formulas.iter_rows(values_only=True))

    headers: list[str] | None = None
    raw_columns: list[list[CellValue]] = []
    rejected: list[RejectedRow] = []
    warnings: list[str] = []
    accepted_rows = 0
    data_rows_seen = 0
    formula_cells = 0
    missing_formula_cells = 0

    for row_number, (values_row, formula_row) in enumerate(
        zip_longest(values_rows, formula_rows, fillvalue=()), start=1
    ):
        values: list[object] = list(values_row)
        formulas: list[object] = list(formula_row)

        if headers is None:
            if row_is_blank(values) and row_is_blank(formulas):
                continue
            headers, header_warnings = sanitize_headers(values)
            warnings.extend(f"Sheet '{title}': {message}" for message in header_warnings)
            if not headers:
                headers = None
                continue
            if len(headers) > limits.max_columns:
                raise LimitExceededError(
                    f"Sheet '{title}' has {len(headers)} columns; the limit is {limits.max_columns}"
                )
            raw_columns = [[] for _ in headers]
            continue

        # A row with a formula but no cached value is not blank even if values are None.
        if row_is_blank(values) and row_is_blank(formulas):
            continue
        data_rows_seen += 1
        if data_rows_seen > limits.max_rows:
            raise LimitExceededError(f"Sheet '{title}' exceeds the {limits.max_rows} row limit")

        width = len(headers)
        extra_cells = max(len(values), len(formulas))
        if any(
            not is_blank_cell(values[i] if i < len(values) else None)
            or not is_blank_cell(formulas[i] if i < len(formulas) else None)
            for i in range(width, extra_cells)
        ):
            rejected.append(RejectedRow(row_number, "contains data beyond the header columns"))
            continue

        row_values: list[CellValue] = []
        reject_reason: str | None = None
        for column_index, header in enumerate(headers):
            cached = values[column_index] if column_index < len(values) else None
            formula = formulas[column_index] if column_index < len(formulas) else None
            is_formula = _formula_text(formula)
            if is_formula:
                formula_cells += 1
                if cached is None or (isinstance(cached, str) and cached.strip() == ""):
                    missing_formula_cells += 1
                    reject_reason = f"formula in column '{header}' has no cached value"
                    break
            cleaned = clean_cell(cached)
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
        return None
    if data_rows_seen == 0 or (accepted_rows == 0 and not rejected):
        warnings.append(f"Sheet '{title}' has no data rows and was skipped")
        return None

    columns: list[ParsedColumn] = [
        build_column(header, index, raw_columns[index], parse_strings=False)
        for index, header in enumerate(headers)
    ]
    for column in columns:
        if column.inferred_type == ColumnType.MIXED:
            warnings.append(
                f"Sheet '{title}': column '{column.name}' has mixed value types "
                "and was stored as text"
            )

    if formula_cells:
        cached = formula_cells - missing_formula_cells
        warnings.append(
            f"Sheet '{title}': {formula_cells} formula cell(s); "
            f"{cached} used cached values, {missing_formula_cells} missing cached value(s)"
        )
    if rejected:
        warnings.append(f"Sheet '{title}': {len(rejected)} row(s) rejected")

    table_name = safe_table_name(title, fallback=f"sheet_{sheet_index}")
    return ParsedTable(
        name=table_name,
        kind=TableKind.DATA,
        columns=columns,
        row_count=accepted_rows,
        rejected_rows=rejected,
        warnings=warnings,
    )
