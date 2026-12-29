"""Unit tests for local type inference, profiling and sensitivity classification."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pytest

from mindweave.ingestion.profile import (
    build_column,
    decimal_scale,
    normalize_header,
    stringify,
)
from mindweave.ingestion.types import ColumnType, Sensitivity


def _csv_column(name: str, values: list[str | None]):
    return build_column(name, 0, list(values), parse_strings=True)


def _native_column(name: str, values: list[object]):
    return build_column(name, 0, list(values), parse_strings=False)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Text inference (CSV)
# ---------------------------------------------------------------------------


def test_leading_zero_identifiers_stay_text() -> None:
    column = _csv_column("zip_code", ["00123", "00456", None])
    assert column.inferred_type == ColumnType.STRING
    assert column.values == ["00123", "00456", None]
    assert column.nullable is True
    assert column.null_count == 1
    assert column.distinct_count == 2
    assert column.is_candidate_key is False
    assert column.role == "attribute"
    assert column.allowed_aggregations == []
    assert column.stats == {"min_length": 5, "max_length": 5, "avg_length": 5.0}


def test_long_digit_identifiers_stay_text() -> None:
    column = _csv_column("account", ["12345678901234567890", "12345678901234567891"])
    assert column.inferred_type == ColumnType.STRING
    assert column.values[0] == "12345678901234567890"


def test_integer_column_with_unique_values_is_candidate_key() -> None:
    column = _csv_column("id", ["1", "2", "3"])
    assert column.inferred_type == ColumnType.INTEGER
    assert column.values == [1, 2, 3]
    assert column.is_candidate_key is True
    assert column.role == "key"
    assert column.allowed_aggregations == ["min", "max"]
    assert column.stats == {
        "min": 1.0,
        "max": 3.0,
        "mean": 2.0,
        "p25": 1.5,
        "p50": 2.0,
        "p75": 2.5,
    }


def test_repeated_integer_column_is_measure() -> None:
    column = _csv_column("quantity", ["10", "10", "30"])
    assert column.inferred_type == ColumnType.INTEGER
    assert column.is_candidate_key is False
    assert column.role == "measure"
    assert column.allowed_aggregations == ["sum", "mean", "median", "min", "max"]
    assert column.stats["mean"] == pytest.approx(16.666667)


def test_decimal_inference_preserves_exact_values() -> None:
    column = _csv_column("amount", ["10.50", "10.50", "0.25"])
    assert column.inferred_type == ColumnType.DECIMAL
    assert column.values == [Decimal("10.50"), Decimal("10.50"), Decimal("0.25")]
    assert column.role == "measure"
    assert column.stats["min"] == 0.25
    assert column.stats["max"] == 10.5
    assert column.stats["p50"] == 10.5
    assert decimal_scale(column.values) == 2


def test_scientific_notation_is_decimal() -> None:
    column = _csv_column("amount", ["1e5", "-2.5E-2"])
    assert column.inferred_type == ColumnType.DECIMAL
    assert column.values == [Decimal("1e5"), Decimal("-2.5E-2")]


def test_excessive_precision_or_scale_falls_back_to_text() -> None:
    assert _csv_column("big", ["12345678901234567890"]).inferred_type == ColumnType.STRING
    assert _csv_column("tiny", ["0.1234567890123456789"]).inferred_type == ColumnType.STRING
    assert _csv_column("wide", ["123456789012345678.5"]).inferred_type == ColumnType.DECIMAL


def test_boolean_inference_is_case_insensitive() -> None:
    column = _csv_column("active", ["true", "FALSE", "True"])
    assert column.inferred_type == ColumnType.BOOLEAN
    assert column.values == [True, False, True]
    assert column.stats == {"true_count": 2, "false_count": 1}


def test_date_inference() -> None:
    column = _csv_column("joined", ["2024-01-02", "2024-01-02", "2024-02-03"])
    assert column.inferred_type == ColumnType.DATE
    assert column.values == [date(2024, 1, 2), date(2024, 1, 2), date(2024, 2, 3)]
    assert column.is_candidate_key is False
    assert column.role == "attribute"
    assert column.allowed_aggregations == ["min", "max"]
    assert column.stats == {"min": "2024-01-02", "max": "2024-02-03"}


def test_datetime_inference_normalises_offsets_to_utc() -> None:
    column = _csv_column("seen_at", ["2024-01-02T03:04:05Z", "2024-01-02 05:00:00+02:00"])
    assert column.inferred_type == ColumnType.DATETIME
    assert column.values == [datetime(2024, 1, 2, 3, 4, 5), datetime(2024, 1, 2, 3, 0, 0)]


def test_mixed_date_and_datetime_promotes_to_datetime() -> None:
    column = _csv_column("seen_at", ["2024-01-02", "2024-01-02T03:04:05"])
    assert column.inferred_type == ColumnType.DATETIME
    assert column.values == [datetime(2024, 1, 2, 0, 0, 0), datetime(2024, 1, 2, 3, 4, 5)]


def test_invalid_dates_stay_text() -> None:
    assert _csv_column("when", ["2024-13-40", "2024-01-01"]).inferred_type == ColumnType.STRING


def test_mixed_csv_numbers_and_text_are_text() -> None:
    column = _csv_column("value", ["1", "two", "3.5"])
    assert column.inferred_type == ColumnType.STRING
    assert column.values == ["1", "two", "3.5"]


def test_empty_column() -> None:
    column = _csv_column("blank", [None, None])
    assert column.inferred_type == ColumnType.EMPTY
    assert column.nullable is True
    assert column.null_count == 2
    assert column.distinct_count == 0
    assert column.is_candidate_key is False
    assert column.role == "attribute"
    assert column.allowed_aggregations == []
    assert column.stats == {}
    assert column.sensitivity == Sensitivity.NONE


# ---------------------------------------------------------------------------
# Native inference (Excel cells)
# ---------------------------------------------------------------------------


def test_native_ints_and_floats_become_decimal() -> None:
    column = _native_column("amount", [1, 2.5, None])
    assert column.inferred_type == ColumnType.DECIMAL
    assert column.values == [Decimal("1"), Decimal("2.5"), None]
    assert column.nullable is True
    assert column.is_candidate_key is False
    assert column.role == "measure"
    assert column.allowed_aggregations[0] == "sum"
    assert column.stats["mean"] == 1.75


def test_native_ints_stay_integer_and_unique() -> None:
    column = _native_column("id", [1, 2, 3])
    assert column.inferred_type == ColumnType.INTEGER
    assert column.is_candidate_key is True


def test_native_bools_are_not_numbers() -> None:
    column = _native_column("flag", [True, 1, "x"])
    assert column.inferred_type == ColumnType.MIXED
    assert column.values == ["true", "1", "x"]
    assert column.is_candidate_key is False
    assert column.role == "attribute"
    assert column.stats == {}


def test_native_dates_and_datetimes_merge() -> None:
    column = _native_column("seen", [date(2024, 1, 2), datetime(2024, 1, 3, 4, 5, 6), None])
    assert column.inferred_type == ColumnType.DATETIME
    assert column.values == [datetime(2024, 1, 2), datetime(2024, 1, 3, 4, 5, 6), None]


def test_native_dates_only() -> None:
    column = _native_column("day", [date(2024, 1, 2), date(2024, 1, 3)])
    assert column.inferred_type == ColumnType.DATE
    assert column.values == [date(2024, 1, 2), date(2024, 1, 3)]
    assert column.is_candidate_key is True


def test_native_empty_and_strings() -> None:
    assert _native_column("x", [None, None]).inferred_type == ColumnType.EMPTY
    col = _native_column("label", ["hello", "hi"])
    assert col.inferred_type == ColumnType.STRING
    assert col.stats == {"min_length": 2, "max_length": 5, "avg_length": 3.5}


# ---------------------------------------------------------------------------
# Sensitivity classification (local)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("header", "expected", "reason_part"),
    [
        ("email", Sensitivity.SENSITIVE, "email"),
        ("userEmail", Sensitivity.SENSITIVE, "email"),
        ("phone_number", Sensitivity.SENSITIVE, "phone"),
        ("mobile", Sensitivity.SENSITIVE, "phone"),
        ("monthly_salary", Sensitivity.SENSITIVE, "financial"),
        ("annual_compensation", Sensitivity.SENSITIVE, "financial"),
        ("aadhaar_number", Sensitivity.SENSITIVE, "national"),
        ("pan", Sensitivity.SENSITIVE, "national"),
        ("ssn", Sensitivity.SENSITIVE, "national"),
        ("password_hash", Sensitivity.SENSITIVE, "credential"),
        ("api_key", Sensitivity.SENSITIVE, "credential"),
        ("access_token", Sensitivity.SENSITIVE, "credential"),
        ("home_address", Sensitivity.SENSITIVE, "address"),
        ("postal_code", Sensitivity.SENSITIVE, "address"),
        ("date_of_birth", Sensitivity.SENSITIVE, "birth"),
        ("dob", Sensitivity.SENSITIVE, "birth"),
        ("full_name", Sensitivity.SENSITIVE, "personal name"),
        ("name", Sensitivity.SENSITIVE, "personal name"),
        ("username", Sensitivity.SENSITIVE, "personal name"),
        ("customer_id", Sensitivity.SENSITIVE, "identifier"),
        ("order_uuid", Sensitivity.SENSITIVE, "identifier"),
        ("credit_card_number", Sensitivity.SENSITIVE, "payment"),
        ("iban", Sensitivity.SENSITIVE, "payment"),
        ("notes", Sensitivity.NEEDS_REVIEW, "free text"),
        ("description", Sensitivity.NEEDS_REVIEW, "free text"),
        ("comments", Sensitivity.NEEDS_REVIEW, "free text"),
        ("text", Sensitivity.NEEDS_REVIEW, "free text"),
        ("summary", Sensitivity.NEEDS_REVIEW, "free text"),
        ("body", Sensitivity.NEEDS_REVIEW, "free text"),
        ("remarks", Sensitivity.NEEDS_REVIEW, "free text"),
        ("department_name", Sensitivity.NONE, None),
        ("job_title", Sensitivity.NONE, None),
        ("budget", Sensitivity.NONE, None),
        ("quantity", Sensitivity.NONE, None),
        ("hire_date", Sensitivity.NONE, None),
        ("is_active", Sensitivity.NONE, None),
        ("city", Sensitivity.NONE, None),
        ("status", Sensitivity.NONE, None),
    ],
)
def test_header_based_sensitivity(
    header: str, expected: Sensitivity, reason_part: str | None
) -> None:
    column = _native_column(header, ["alpha", "beta"])
    assert column.sensitivity == expected
    if reason_part is None:
        assert column.sensitivity_reason is None
    else:
        assert column.sensitivity_reason is not None
        assert reason_part in column.sensitivity_reason


def test_sensitive_header_takes_precedence_over_free_text() -> None:
    column = _native_column("email_notes", ["alpha", "beta"])
    assert column.sensitivity == Sensitivity.SENSITIVE
    assert column.sensitivity_reason == "email address"


def test_value_based_email_detection() -> None:
    column = _native_column("value", ["a@example.com", "b@example.org", "c@test.co"])
    assert column.sensitivity == Sensitivity.SENSITIVE
    assert column.sensitivity_reason == "email address values"


def test_value_based_phone_detection() -> None:
    column = _native_column("value", ["415-555-0101", "4155550102", "+14155550103"])
    assert column.sensitivity == Sensitivity.SENSITIVE
    assert column.sensitivity_reason == "phone number values"


def test_value_based_national_identifier_detection() -> None:
    pan = _native_column("value", ["ABCDE1234F", "XYZAB6789K"])
    assert pan.sensitivity == Sensitivity.SENSITIVE
    assert pan.sensitivity_reason == "national identifier values"
    aadhaar = _native_column("value", ["1234 5678 9012", "2345 6789 0123"])
    assert aadhaar.sensitivity == Sensitivity.SENSITIVE
    assert aadhaar.sensitivity_reason == "national identifier values"


def test_value_based_payment_card_detection() -> None:
    column = _native_column("value", ["4111 1111 1111 1111", "5500 0000 0000 0004"])
    assert column.sensitivity == Sensitivity.SENSITIVE
    assert column.sensitivity_reason == "payment card values"


def test_long_free_text_is_flagged_for_review() -> None:
    column = _native_column("value", ["x" * 90, "y" * 95])
    assert column.sensitivity == Sensitivity.NEEDS_REVIEW
    assert column.sensitivity_reason == "free text column"


def test_ordinary_short_text_is_not_sensitive() -> None:
    column = _native_column("value", ["red", "green", "blue"])
    assert column.sensitivity == Sensitivity.NONE
    assert column.sensitivity_reason is None


def test_value_match_below_threshold_is_not_sensitive() -> None:
    column = _native_column("value", ["a@example.com", "green", "blue"])
    assert column.sensitivity == Sensitivity.NONE


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("monthlySalary", ["monthly", "salary"]),
        ("PAN Number!", ["pan", "number"]),
        ("first-name", ["first", "name"]),
        ("  Department_ID ", ["department", "id"]),
    ],
)
def test_normalize_header(header: str, expected: list[str]) -> None:
    assert normalize_header(header) == expected


def test_stringify() -> None:
    assert stringify(True) == "true"
    assert stringify(False) == "false"
    assert stringify(date(2024, 1, 2)) == "2024-01-02"
    assert stringify(datetime(2024, 1, 2, 3, 4, 5)) == "2024-01-02T03:04:05"
    assert stringify(Decimal("10.50")) == "10.50"
    assert stringify(7) == "7"


def test_decimal_scale() -> None:
    assert decimal_scale([Decimal("1.230"), Decimal("2"), None, Decimal("3.1")]) == 3
    assert decimal_scale([1, None]) == 0
