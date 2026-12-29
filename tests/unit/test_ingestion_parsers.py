"""Unit tests for the XLSX, CSV and PDF parsers and the file dispatcher."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pymupdf
import pytest
from openpyxl import Workbook

from mindweave.ingestion.csv_file import parse_csv
from mindweave.ingestion.pdf import parse_pdf
from mindweave.ingestion.runner import (
    parse_file,
    source_type_for_filename,
    verify_content_signature,
)
from mindweave.ingestion.tabular import sanitize_headers
from mindweave.ingestion.types import (
    ColumnType,
    IngestError,
    LimitExceededError,
    ParseLimits,
    Sensitivity,
    SourceType,
    TableKind,
    UnsupportedFileTypeError,
)
from mindweave.ingestion.workbook import parse_xlsx


def _save_workbook(path: Path, sheets: dict[str, list[list[object]]]) -> None:
    workbook = Workbook()
    workbook.remove(workbook.active)
    for title, rows in sheets.items():
        sheet = workbook.create_sheet(title)
        for row in rows:
            sheet.append(row)
    workbook.save(path)


def _make_pdf(path: Path, pages: list[str]) -> None:
    document = pymupdf.open()
    for text in pages:
        page = document.new_page()
        if text:
            page.insert_text((72, 72), text)
    document.save(path)
    document.close()


# ---------------------------------------------------------------------------
# Header sanitisation
# ---------------------------------------------------------------------------


def test_sanitize_headers_blank_duplicate_and_long() -> None:
    raw = ["name", None, "name", "NAME", "x" * 210, ""]
    headers, warnings = sanitize_headers(raw)
    assert headers == ["name", "column_2", "name_2", "NAME_3", "x" * 200]
    assert any("blank header at position 2" in w for w in warnings)
    assert any("duplicate header 'name' renamed to 'name_2'" in w for w in warnings)
    assert any("duplicate header 'NAME' renamed to 'NAME_3'" in w for w in warnings)
    assert any("truncated to 200 characters" in w for w in warnings)


# ---------------------------------------------------------------------------
# XLSX
# ---------------------------------------------------------------------------


def test_parse_xlsx_profiles_sheets_and_records_rejected_rows(tmp_path: Path) -> None:
    path = tmp_path / "employees.xlsx"
    _save_workbook(
        path,
        {
            "Data": [
                ["id", "amount", "kind"],
                [1, 10.5, "a"],
                [2, "=B2*2", "b"],
                [3, "#REF!", "c"],
                [4, 1.0, "d", "extra"],
            ],
            "Lookup": [
                ["code", "label"],
                ["001", "Zero one"],
                [None, None],
                ["002", "Zero two"],
                ["003", "Zero three"],
            ],
        },
    )

    result = parse_xlsx(path, limits=ParseLimits())

    assert [table.name for table in result.tables] == ["Data", "Lookup"]
    assert result.table_count == 2
    assert result.row_count == 4
    assert result.rejected_row_count == 3
    assert result.page_count is None

    data = result.tables[0]
    assert data.kind == TableKind.DATA
    assert data.row_count == 1
    assert [row.row_number for row in data.rejected_rows] == [3, 4, 5]
    assert "no cached value" in data.rejected_rows[0].reason
    assert "#REF!" in data.rejected_rows[1].reason
    assert "beyond the header columns" in data.rejected_rows[2].reason

    ids, amount, kind = data.columns
    assert ids.name == "id"
    assert ids.inferred_type == ColumnType.INTEGER
    assert ids.values == [1]
    assert ids.is_candidate_key is True
    assert ids.sensitivity == Sensitivity.SENSITIVE
    assert ids.sensitivity_reason == "identifier"
    assert amount.inferred_type == ColumnType.DECIMAL
    assert amount.values == [Decimal("10.5")]
    assert kind.values == ["a"]
    assert any("1 formula cell(s)" in w for w in data.warnings)
    assert any("3 row(s) rejected" in w for w in data.warnings)

    lookup = result.tables[1]
    assert lookup.row_count == 3
    code, label = lookup.columns
    assert code.inferred_type == ColumnType.STRING
    assert code.values == ["001", "002", "003"]
    assert code.is_candidate_key is True
    assert code.role == "key"
    assert label.sensitivity == Sensitivity.NONE

    # Header "id" is classified sensitive, so external processing is blocked.
    assert result.has_sensitive is True
    assert result.has_needs_review is False
    assert result.external_processing_allowed is False


def test_parse_xlsx_native_types_and_mixed_warning(tmp_path: Path) -> None:
    path = tmp_path / "types.xlsx"
    _save_workbook(
        path,
        {
            "Mixed": [
                ["value", "flag", "day", "seen", "blank"],
                [1, True, date(2024, 1, 15), date(2024, 1, 15), None],
                ["two", False, date(2024, 1, 16), "2024-01-16T09:30:00", None],
                [True, True, date(2024, 1, 17), date(2024, 1, 17), None],
            ]
        },
    )
    result = parse_xlsx(path, limits=ParseLimits())
    table = result.tables[0]
    assert table.name == "Mixed"
    value, flag, day, seen, blank = table.columns

    assert value.inferred_type == ColumnType.MIXED
    assert value.values == ["1", "two", "true"]
    assert value.is_candidate_key is False
    assert any("mixed value types" in w for w in table.warnings)

    assert flag.inferred_type == ColumnType.BOOLEAN
    assert flag.values == [True, False, True]
    # openpyxl returns date-formatted cells as datetimes at midnight.
    assert day.inferred_type == ColumnType.DATETIME
    assert day.values[0] == datetime(2024, 1, 15)
    assert seen.inferred_type == ColumnType.MIXED  # datetime + text
    assert blank.inferred_type == ColumnType.EMPTY
    assert table.row_count == 3
    assert result.external_processing_allowed is True


def test_parse_xlsx_skips_leading_blank_rows_and_uses_first_header(tmp_path: Path) -> None:
    path = tmp_path / "offset.xlsx"
    _save_workbook(
        path,
        {
            "Sheet": [
                [None, None],
                ["a", "b"],
                [None, None],
                [1, 2],
            ]
        },
    )
    result = parse_xlsx(path, limits=ParseLimits())
    assert result.tables[0].name == "Sheet"
    assert result.tables[0].row_count == 1
    assert [c.name for c in result.tables[0].columns] == ["a", "b"]


def test_parse_xlsx_sanitises_headers_and_flags_duplicates(tmp_path: Path) -> None:
    path = tmp_path / "headers.xlsx"
    _save_workbook(
        path,
        {
            "Headers": [
                ["name", None, "name", "NAME"],
                [1, 2, 3, 4],
            ]
        },
    )
    result = parse_xlsx(path, limits=ParseLimits())
    table = result.tables[0]
    assert [column.name for column in table.columns] == [
        "name",
        "column_2",
        "name_2",
        "NAME_3",
    ]
    assert any("blank header" in w for w in table.warnings)
    assert any("duplicate header" in w for w in table.warnings)


def test_parse_xlsx_skips_empty_and_header_only_sheets(tmp_path: Path) -> None:
    path = tmp_path / "empty.xlsx"
    _save_workbook(path, {"Empty": [], "HeaderOnly": [["a", "b"]]})
    with pytest.raises(IngestError, match="no data rows"):
        parse_xlsx(path, limits=ParseLimits())


def test_parse_xlsx_rejects_non_zip_content(tmp_path: Path) -> None:
    path = tmp_path / "broken.xlsx"
    path.write_bytes(b"PK\x03\x04this is not a workbook")
    with pytest.raises(IngestError, match=r"not a valid \.xlsx"):
        parse_xlsx(path, limits=ParseLimits())


def test_parse_xlsx_enforces_limits(tmp_path: Path) -> None:
    two_sheets = tmp_path / "two.xlsx"
    _save_workbook(two_sheets, {"A": [["x"], [1]], "B": [["x"], [2]]})
    with pytest.raises(LimitExceededError, match="2 sheets"):
        parse_xlsx(two_sheets, limits=ParseLimits(max_sheets=1))

    wide = tmp_path / "wide.xlsx"
    _save_workbook(wide, {"Wide": [["a", "b", "c"], [1, 2, 3]]})
    with pytest.raises(LimitExceededError, match="3 columns"):
        parse_xlsx(wide, limits=ParseLimits(max_columns=2))

    tall = tmp_path / "tall.xlsx"
    _save_workbook(tall, {"Tall": [["a"], [1], [2], [3]]})
    with pytest.raises(LimitExceededError, match="row limit"):
        parse_xlsx(tall, limits=ParseLimits(max_rows=2))


# ---------------------------------------------------------------------------
# CSV
# ---------------------------------------------------------------------------


def test_parse_csv_profiles_quoted_values_and_types(tmp_path: Path) -> None:
    path = tmp_path / "scores.csv"
    path.write_text(
        "\ufeffname,score,ratio,active,joined\n"
        '"Smith, Jane",10,0.5,true,2024-01-02\n'
        "\n"
        "Bob,10,0.5,false,2024-02-03\n"
        "Cara,20,1.25,true,2024-03-04\n",
        encoding="utf-8",
    )
    result = parse_csv(path, table_name="Scores", limits=ParseLimits())
    assert result.table_count == 1
    assert result.row_count == 3
    table = result.tables[0]
    assert table.name == "Scores"
    assert table.kind == TableKind.DATA
    name, score, ratio, active, joined = table.columns

    assert name.inferred_type == ColumnType.STRING
    assert name.values == ["Smith, Jane", "Bob", "Cara"]
    assert name.is_candidate_key is True
    assert name.role == "key"
    assert name.sensitivity == Sensitivity.SENSITIVE
    assert name.sensitivity_reason == "personal name"

    assert score.inferred_type == ColumnType.INTEGER
    assert score.values == [10, 10, 20]
    assert score.is_candidate_key is False
    assert score.role == "measure"
    assert score.stats["mean"] == pytest.approx(13.333333)

    assert ratio.inferred_type == ColumnType.DECIMAL
    assert ratio.values == [Decimal("0.5"), Decimal("0.5"), Decimal("1.25")]
    assert ratio.stats["mean"] == 0.75

    assert active.inferred_type == ColumnType.BOOLEAN
    assert active.stats == {"true_count": 2, "false_count": 1}

    assert joined.inferred_type == ColumnType.DATE
    assert joined.is_candidate_key is True
    assert joined.stats == {"min": "2024-01-02", "max": "2024-03-04"}

    assert result.has_sensitive is True
    assert result.external_processing_allowed is False


def test_parse_csv_semicolon_and_cp1252_fallback(tmp_path: Path) -> None:
    path = tmp_path / "cities.csv"
    path.write_bytes("code;city;qty\n001;München;1\n002;Café;2\n".encode("cp1252"))
    result = parse_csv(path, table_name="Cities", limits=ParseLimits())
    table = result.tables[0]
    code, city, qty = table.columns
    assert code.inferred_type == ColumnType.STRING
    assert code.values == ["001", "002"]
    assert city.values == ["München", "Café"]
    assert qty.values == [1, 2]
    assert any("Windows-1252" in w for w in table.warnings)
    assert result.external_processing_allowed is True


def test_parse_csv_rejects_extra_columns_and_error_values(tmp_path: Path) -> None:
    path = tmp_path / "rows.csv"
    path.write_text("id,val\n1,x\n2,y,extra\n3,#N/A\n4,z\n", encoding="utf-8")
    result = parse_csv(path, table_name="Rows", limits=ParseLimits())
    table = result.tables[0]
    assert table.row_count == 2
    assert table.columns[0].values == [1, 4]
    assert [row.row_number for row in table.rejected_rows] == [3, 4]
    assert "beyond the header columns" in table.rejected_rows[0].reason
    assert "#N/A" in table.rejected_rows[1].reason
    assert any("2 row(s) rejected" in w for w in table.warnings)


def test_parse_csv_rejects_binary_empty_and_header_only_files(tmp_path: Path) -> None:
    binary = tmp_path / "binary.csv"
    binary.write_bytes(b"a,b\n1,\x002\n")
    with pytest.raises(IngestError, match="binary data"):
        parse_csv(binary, table_name="t", limits=ParseLimits())

    empty = tmp_path / "empty.csv"
    empty.write_text("   \n\n", encoding="utf-8")
    with pytest.raises(IngestError, match="CSV file is empty"):
        parse_csv(empty, table_name="t", limits=ParseLimits())

    header_only = tmp_path / "header.csv"
    header_only.write_text("a,b\n", encoding="utf-8")
    with pytest.raises(IngestError, match="no data rows"):
        parse_csv(header_only, table_name="t", limits=ParseLimits())


def test_parse_csv_enforces_limits_and_truncates_table_name(tmp_path: Path) -> None:
    path = tmp_path / "data.csv"
    path.write_text("a,b,c\n1,2,3\n", encoding="utf-8")
    with pytest.raises(LimitExceededError, match="3 columns"):
        parse_csv(path, table_name="t", limits=ParseLimits(max_columns=2))

    tall = tmp_path / "tall.csv"
    tall.write_text("a\n1\n2\n3\n", encoding="utf-8")
    with pytest.raises(LimitExceededError, match="row limit"):
        parse_csv(tall, table_name="t", limits=ParseLimits(max_rows=2))

    result = parse_csv(tall, table_name="x" * 140, limits=ParseLimits())
    assert result.tables[0].name == "x" * 120


# ---------------------------------------------------------------------------
# PDF
# ---------------------------------------------------------------------------


def test_parse_pdf_extracts_pages_as_document_table(tmp_path: Path) -> None:
    path = tmp_path / "handbook.pdf"
    _make_pdf(path, ["Employee handbook page one", "Employee handbook page two"])
    result = parse_pdf(path, limits=ParseLimits())

    assert result.page_count == 2
    assert result.table_count == 1
    assert result.row_count == 2
    table = result.tables[0]
    assert table.name == "pages"
    assert table.kind == TableKind.DOCUMENT
    page_number, text, char_count = table.columns

    assert page_number.inferred_type == ColumnType.INTEGER
    assert page_number.values == [1, 2]
    assert page_number.is_candidate_key is True
    assert page_number.role == "key"

    assert text.inferred_type == ColumnType.STRING
    assert isinstance(text.values[0], str)
    assert "Employee handbook page one" in text.values[0]
    assert text.sensitivity == Sensitivity.NEEDS_REVIEW
    assert text.sensitivity_reason == "free text column"

    assert char_count.inferred_type == ColumnType.INTEGER
    assert char_count.values == [len(text.values[0]), len(text.values[1])]
    assert char_count.is_candidate_key is False
    assert char_count.role == "measure"

    assert result.has_needs_review is True
    assert result.external_processing_allowed is False
    assert table.warnings == []


def test_parse_pdf_flags_scanned_pages_without_text(tmp_path: Path) -> None:
    scanned = tmp_path / "scanned.pdf"
    _make_pdf(scanned, ["", ""])
    result = parse_pdf(scanned, limits=ParseLimits())
    table = result.tables[0]
    assert result.page_count == 2
    assert any("No extractable text found" in w for w in table.warnings)
    assert table.row_count == 2
    assert table.columns[1].sensitivity == Sensitivity.NEEDS_REVIEW

    partial = tmp_path / "partial.pdf"
    _make_pdf(partial, ["Some text", ""])
    partial_result = parse_pdf(partial, limits=ParseLimits())
    assert any(
        "1 of 2 page(s) have no extractable text" in w for w in partial_result.tables[0].warnings
    )


def test_parse_pdf_errors_and_limits(tmp_path: Path) -> None:
    invalid = tmp_path / "not.pdf"
    invalid.write_bytes(b"this is not a pdf")
    with pytest.raises(IngestError, match="not a valid PDF"):
        parse_pdf(invalid, limits=ParseLimits())

    protected = tmp_path / "protected.pdf"
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 72), "Secret")
    document.save(
        protected,
        encryption=pymupdf.PDF_ENCRYPT_AES_256,
        owner_pw="owner",
        user_pw="user",
    )
    document.close()
    with pytest.raises(IngestError, match="Password-protected"):
        parse_pdf(protected, limits=ParseLimits())

    long_pdf = tmp_path / "long.pdf"
    _make_pdf(long_pdf, ["a", "b", "c"])
    with pytest.raises(LimitExceededError, match="3 pages"):
        parse_pdf(long_pdf, limits=ParseLimits(max_pdf_pages=2))


# ---------------------------------------------------------------------------
# Dispatcher / signatures
# ---------------------------------------------------------------------------


def test_source_type_for_filename() -> None:
    assert source_type_for_filename("a.XLSX") == SourceType.XLSX
    assert source_type_for_filename("dir/b.csv") == SourceType.CSV
    assert source_type_for_filename("report.Pdf") == SourceType.PDF
    assert source_type_for_filename("notes.txt") == SourceType.TXT
    assert source_type_for_filename("policy.docx") == SourceType.DOCX
    assert source_type_for_filename("employees.sqlite") == SourceType.SQLITE
    for bad in ("a.exe", "a.xls", "a.zip", "no_extension"):
        with pytest.raises(UnsupportedFileTypeError):
            source_type_for_filename(bad)


def test_verify_content_signature() -> None:
    verify_content_signature(SourceType.XLSX, b"PK\x03\x04rest")
    verify_content_signature(SourceType.PDF, b"%PDF-1.7\n")
    verify_content_signature(SourceType.CSV, b"a,b\n1,2\n")
    with pytest.raises(UnsupportedFileTypeError):
        verify_content_signature(SourceType.XLSX, b"plain text")
    with pytest.raises(UnsupportedFileTypeError):
        verify_content_signature(SourceType.PDF, b"plain text")
    with pytest.raises(UnsupportedFileTypeError):
        verify_content_signature(SourceType.CSV, b"a,\x00b")


def test_parse_file_dispatches_csv(tmp_path: Path) -> None:
    path = tmp_path / "table.csv"
    path.write_text("a,b\n1,2\n", encoding="utf-8")
    result = parse_file(SourceType.CSV, path, table_name="table", limits=ParseLimits())
    assert result.tables[0].name == "table"
    assert result.row_count == 1
