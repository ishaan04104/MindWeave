"""Helpers shared by the tabular parsers (XLSX and CSV)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime, time
from typing import cast

from mindweave.ingestion.profile import stringify
from mindweave.ingestion.types import CellValue

ERROR_VALUES = frozenset(
    {
        "#REF!",
        "#DIV/0!",
        "#N/A",
        "#VALUE!",
        "#NAME?",
        "#NUM!",
        "#NULL!",
        "#SPILL!",
        "#CALC!",
        "#GETTING_DATA",
    }
)

MAX_COLUMN_NAME_LENGTH = 200
MAX_TABLE_NAME_LENGTH = 120


def is_blank_cell(value: object) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == "")


def row_is_blank(values: Sequence[object]) -> bool:
    return all(is_blank_cell(value) for value in values)


def clean_cell(value: object) -> CellValue:
    """Normalise one parsed cell: trim text, blank -> None, drop time values to text."""
    if value is None:
        return None
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    if isinstance(value, time):
        return value.isoformat()
    if isinstance(value, float) and (value != value or value in {float("inf"), float("-inf")}):
        return None
    return cast(CellValue, value)


def header_text(value: object) -> str:
    """Render a header cell for display; dates/bools use stable text."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, (str, int, float)):
        return str(value).strip()
    return stringify(cast(CellValue, value))


def sanitize_headers(raw_cells: Sequence[object]) -> tuple[list[str], list[str]]:
    """Turn a raw header row into unique, non-blank column names.

    Trailing blank cells are dropped (they do not define columns). Interior blank
    names become ``column_<n>`` and case-insensitive duplicates get a numeric
    suffix; both produce warnings for the dataset owner.
    """
    cells = list(raw_cells)
    while cells and is_blank_cell(cells[-1]):
        cells.pop()

    headers: list[str] = []
    warnings: list[str] = []
    used: set[str] = set()
    for index, cell in enumerate(cells):
        text = header_text(cell)
        if len(text) > MAX_COLUMN_NAME_LENGTH:
            text = text[:MAX_COLUMN_NAME_LENGTH]
            warnings.append(
                f"header at position {index + 1} truncated to {MAX_COLUMN_NAME_LENGTH} characters"
            )
        if not text:
            text = f"column_{index + 1}"
            warnings.append(f"blank header at position {index + 1} replaced with '{text}'")
        candidate = text
        key = candidate.lower()
        if key in used:
            suffix = 2
            while f"{text}_{suffix}".lower() in used:
                suffix += 1
            candidate = f"{text}_{suffix}"
            warnings.append(f"duplicate header '{text}' renamed to '{candidate}'")
            key = candidate.lower()
        used.add(key)
        headers.append(candidate)
    return headers, warnings


def safe_table_name(name: str, *, fallback: str = "data") -> str:
    cleaned = " ".join(name.strip().split())
    if not cleaned:
        cleaned = fallback
    return cleaned[:MAX_TABLE_NAME_LENGTH]
