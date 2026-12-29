"""Column type inference, profiling and local sensitive-column classification.

Everything here runs locally on the parsed column values. No value ever leaves
the process during ingestion; only aggregate profiles and sensitivity labels are
stored, and the version is blocked from external processing until reviewed when
any sensitive or uncertain content is present.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Sequence
from datetime import UTC, date, datetime, time
from decimal import Decimal, InvalidOperation
from typing import Any

from mindweave.ingestion.types import (
    CellValue,
    ColumnType,
    ParsedColumn,
    Sensitivity,
)

# ---------------------------------------------------------------------------
# Text helpers and coercion
# ---------------------------------------------------------------------------

_INT_RE = re.compile(r"^[+-]?\d+$")
_DECIMAL_RE = re.compile(r"^[+-]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DATETIME_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?$"
)

_MAX_EXACT_INT_DIGITS = 15  # larger integers are identifiers (keep as text)


def stringify(value: CellValue) -> str:
    """Stable text rendering used for MIXED columns and value inspection."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return format(value, "f")
    return str(value)


def _int_text_ok(text: str) -> bool:
    if not _INT_RE.fullmatch(text):
        return False
    digits = text.lstrip("+-")
    if len(digits) > 1 and digits[0] == "0":
        return False  # preserve leading zeros (identifiers)
    return len(digits) <= _MAX_EXACT_INT_DIGITS


_MAX_DECIMAL_INT_DIGITS = 18
_MAX_DECIMAL_SCALE = 18


def _decimal_text_ok(text: str) -> bool:
    if not _DECIMAL_RE.fullmatch(text):
        return False
    mantissa = re.split(r"[eE]", text, maxsplit=1)[0].lstrip("+-")
    if "." in mantissa:
        int_part = mantissa.split(".", maxsplit=1)[0]
        if len(int_part) > 1 and int_part[0] == "0":
            return False
    elif not _int_text_ok(mantissa):
        # An integer-shaped string must pass the integer rules (leading zeros, size).
        return False
    # Parquet DECIMAL is decimal128(38, scale). Keeping at most 18 integer and
    # 18 fractional digits per value guarantees every column stays representable.
    try:
        parts = Decimal(text).as_tuple()
    except InvalidOperation:  # pragma: no cover - regex already validated the syntax
        return False
    exponent = parts.exponent
    if not isinstance(exponent, int):  # pragma: no cover - finite values only
        return False
    scale = max(0, -exponent)
    integer_digits = max(0, len(parts.digits) + exponent)
    return scale <= _MAX_DECIMAL_SCALE and integer_digits <= _MAX_DECIMAL_INT_DIGITS


def _parse_temporal(text: str) -> date | datetime | None:
    if _DATE_RE.fullmatch(text):
        try:
            return date.fromisoformat(text)
        except ValueError:
            return None
    if _DATETIME_RE.fullmatch(text):
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone(UTC).replace(tzinfo=None)
        return parsed
    return None


def _is_number(value: object) -> bool:
    return isinstance(value, (int, float, Decimal)) and not isinstance(value, bool)


def _is_finite_number(value: object) -> bool:
    if isinstance(value, Decimal):
        return value.is_finite()
    if isinstance(value, float):
        return math.isfinite(value)
    return isinstance(value, int) and not isinstance(value, bool)


def _to_decimal(value: object) -> Decimal:
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def _convert_string_column(
    raw_values: list[CellValue],
) -> tuple[ColumnType, list[CellValue]]:
    """Coerce a CSV-style text column to the narrowest type that fits every value."""
    texts = [v for v in raw_values if v is not None]
    if not texts:
        return ColumnType.EMPTY, [None] * len(raw_values)
    assert all(isinstance(v, str) for v in texts)
    non_null = [v for v in texts if isinstance(v, str)]

    if all(_int_text_ok(text) for text in non_null):
        return ColumnType.INTEGER, [None if v is None else int(str(v)) for v in raw_values]
    if all(_decimal_text_ok(text) for text in non_null):
        return ColumnType.DECIMAL, [None if v is None else Decimal(str(v)) for v in raw_values]

    lowered = [text.strip().lower() for text in non_null]
    if all(token in {"true", "false"} for token in lowered):
        return ColumnType.BOOLEAN, [
            None if v is None else str(v).strip().lower() == "true" for v in raw_values
        ]

    temporals = [_parse_temporal(text.strip()) for text in non_null]
    if all(parsed is not None for parsed in temporals):
        has_datetime = any(isinstance(parsed, datetime) for parsed in temporals)
        if has_datetime:
            converted: list[CellValue] = []
            for value in raw_values:
                if value is None:
                    converted.append(None)
                    continue
                parsed = _parse_temporal(str(value).strip())
                if isinstance(parsed, datetime):
                    converted.append(parsed)
                elif isinstance(parsed, date):
                    converted.append(datetime.combine(parsed, time.min))
                else:  # pragma: no cover - guarded by the all(...) check above
                    converted.append(None)
            return ColumnType.DATETIME, converted
        dates: list[CellValue] = []
        for value in raw_values:
            if value is None:
                dates.append(None)
                continue
            parsed = _parse_temporal(str(value).strip())
            dates.append(parsed if isinstance(parsed, date) else None)
        return ColumnType.DATE, dates

    return ColumnType.STRING, list(raw_values)


def _convert_native_column(
    raw_values: list[CellValue],
) -> tuple[ColumnType, list[CellValue]]:
    """Infer a type for values that already carry Python types (Excel cells)."""
    non_null = [v for v in raw_values if v is not None]
    if not non_null:
        return ColumnType.EMPTY, [None] * len(raw_values)

    if all(isinstance(v, bool) for v in non_null):
        return ColumnType.BOOLEAN, list(raw_values)

    if all(isinstance(v, int) and not isinstance(v, bool) for v in non_null):
        return ColumnType.INTEGER, list(raw_values)

    if all(_is_finite_number(v) for v in non_null):
        converted: list[CellValue] = []
        for value in raw_values:
            if value is None:
                converted.append(None)
            elif _is_finite_number(value):
                converted.append(_to_decimal(value))
            else:  # pragma: no cover - guarded by the all(...) check above
                converted.append(None)
        return ColumnType.DECIMAL, converted

    if all(isinstance(v, (date, datetime)) for v in non_null):
        if any(isinstance(v, datetime) for v in non_null):
            converted_dt: list[CellValue] = []
            for value in raw_values:
                if isinstance(value, datetime):
                    converted_dt.append(value.replace(tzinfo=None))
                elif isinstance(value, date):
                    converted_dt.append(datetime.combine(value, time.min))
                else:
                    converted_dt.append(None)
            return ColumnType.DATETIME, converted_dt
        dates: list[CellValue] = []
        for value in raw_values:
            if isinstance(value, datetime):
                dates.append(value.date())
            elif isinstance(value, date):
                dates.append(value)
            else:
                dates.append(None)
        return ColumnType.DATE, dates

    if all(isinstance(v, str) for v in non_null):
        return ColumnType.STRING, list(raw_values)

    # Mixed native types: keep every value as text so Parquet stays well typed.
    return ColumnType.MIXED, [None if v is None else stringify(v) for v in raw_values]


# ---------------------------------------------------------------------------
# Statistics
# ---------------------------------------------------------------------------


def _quantile(sorted_values: list[float], fraction: float) -> float:
    if len(sorted_values) == 1:
        return sorted_values[0]
    position = (len(sorted_values) - 1) * fraction
    lower = math.floor(position)
    upper = math.ceil(position)
    weight = position - lower
    return sorted_values[lower] * (1 - weight) + sorted_values[upper] * weight


def _numeric_stats(values: Sequence[int | float | Decimal]) -> dict[str, float | int]:
    floats = sorted(float(v) for v in values)
    count = len(floats)
    return {
        "min": floats[0],
        "max": floats[-1],
        "mean": round(sum(floats) / count, 6),
        "p25": round(_quantile(floats, 0.25), 6),
        "p50": round(_quantile(floats, 0.50), 6),
        "p75": round(_quantile(floats, 0.75), 6),
    }


def _column_stats(inferred_type: ColumnType, values: list[CellValue]) -> dict[str, Any]:
    non_null = [v for v in values if v is not None]
    if not non_null:
        return {}
    if inferred_type == ColumnType.INTEGER:
        ints = [int(v) for v in non_null if isinstance(v, int) and not isinstance(v, bool)]
        return _numeric_stats(ints)
    if inferred_type == ColumnType.DECIMAL:
        decimals = [_to_decimal(v) for v in non_null if _is_number(v)]
        return _numeric_stats(decimals)
    if inferred_type in {ColumnType.DATE, ColumnType.DATETIME}:
        render = [
            v.isoformat() if isinstance(v, (date, datetime)) else stringify(v) for v in non_null
        ]
        return {"min": min(render), "max": max(render)}
    if inferred_type == ColumnType.BOOLEAN:
        true_count = sum(1 for v in non_null if v is True)
        return {"true_count": true_count, "false_count": len(non_null) - true_count}
    if inferred_type == ColumnType.STRING:
        lengths = [len(str(v)) for v in non_null]
        return {
            "min_length": min(lengths),
            "max_length": max(lengths),
            "avg_length": round(sum(lengths) / len(lengths), 2),
        }
    return {}


# ---------------------------------------------------------------------------
# Sensitive-column classification (local)
# ---------------------------------------------------------------------------

_Phrase = tuple[str, ...]
_NAME_RULES: tuple[tuple[str, tuple[_Phrase, ...]], ...] = (
    (
        "credential",
        (
            ("password",),
            ("passwd",),
            ("passcode",),
            ("secret",),
            ("api", "key"),
            ("access", "token"),
            ("auth", "token"),
            ("token",),
            ("cvv",),
            ("cvc",),
        ),
    ),
    (
        "payment or bank identifier",
        (
            ("credit", "card"),
            ("debit", "card"),
            ("card", "number"),
            ("card", "no"),
            ("iban",),
            ("bank", "account"),
            ("account", "number"),
            ("routing", "number"),
            ("upi",),
            ("upi", "id"),
            ("swift",),
            ("ifsc",),
        ),
    ),
    (
        "national identifier",
        (
            ("aadhaar",),
            ("aadhar",),
            ("pan",),
            ("pan", "number"),
            ("pan", "card"),
            ("passport",),
            ("passport", "number"),
            ("ssn",),
            ("social", "security"),
            ("national", "id"),
            ("national", "identifier"),
            ("tax", "id"),
            ("tin",),
            ("voter", "id"),
            ("driving", "licence"),
            ("driving", "license"),
            ("driver", "license"),
            ("driver", "licence"),
        ),
    ),
    (
        "email address",
        (("email",), ("email", "address"), ("e", "mail"), ("mail", "id")),
    ),
    (
        "phone number",
        (
            ("phone",),
            ("phone", "number"),
            ("mobile",),
            ("mobile", "number"),
            ("contact", "number"),
            ("telephone",),
            ("whatsapp",),
            ("cell", "phone"),
        ),
    ),
    (
        "address",
        (
            ("address",),
            ("street", "address"),
            ("home", "address"),
            ("postal", "code"),
            ("postcode",),
            ("pincode",),
            ("pin", "code"),
            ("zip",),
            ("zip", "code"),
            ("zipcode",),
        ),
    ),
    (
        "date of birth",
        (("dob",), ("date", "of", "birth"), ("birth", "date"), ("birthdate",), ("birthday",)),
    ),
    (
        "personal name",
        (
            ("full", "name"),
            ("first", "name"),
            ("last", "name"),
            ("surname",),
            ("employee", "name"),
            ("customer", "name"),
            ("patient", "name"),
            ("user", "name"),
            ("username",),
            ("father", "name"),
            ("mother", "name"),
            ("middle", "name"),
            ("member", "name"),
            ("student", "name"),
            ("maiden", "name"),
        ),
    ),
    (
        "financial amount",
        (
            ("salary",),
            ("monthly", "salary"),
            ("annual", "salary"),
            ("wage",),
            ("wages",),
            ("compensation",),
            ("income",),
            ("bonus",),
            ("ctc",),
            ("payroll",),
            ("gross", "pay"),
            ("net", "pay"),
            ("basic", "pay"),
            ("earnings",),
            ("take", "home"),
            ("pension",),
            ("stipend",),
        ),
    ),
    (
        "identifier",
        (("id",), ("identifier",), ("uuid",), ("guid",), ("serial", "number")),
    ),
)

_FREE_TEXT_PHRASES: tuple[_Phrase, ...] = (
    ("notes",),
    ("note",),
    ("description",),
    ("comment",),
    ("comments",),
    ("remarks",),
    ("remark",),
    ("text",),
    ("free", "text"),
    ("message",),
    ("messages",),
    ("body",),
    ("summary",),
    ("content",),
    ("bio",),
)

_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
_PHONE_RE = re.compile(r"^\+?\d[\d\s().-]{7,18}\d$")
_PAN_RE = re.compile(r"^[A-Z]{5}\d{4}[A-Z]$")
_AADHAAR_RE = re.compile(r"^\d{4}[\s-]?\d{4}[\s-]?\d{4}$")
_CARD_RE = re.compile(r"^(?:\d{13,19}|\d{4}(?:[\s-]\d{4}){2,4})$")


def normalize_header(name: str) -> list[str]:
    """Split camelCase and punctuation so header keywords can be matched as tokens."""
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name)
    normalised = re.sub(r"[^a-z0-9]+", " ", spaced.lower()).strip()
    return normalised.split()


def _has_phrase(tokens: list[str], phrase: _Phrase) -> bool:
    size = len(phrase)
    if size == 0 or size > len(tokens):
        return False
    return any(tuple(tokens[i : i + size]) == phrase for i in range(len(tokens) - size + 1))


def _has_any_phrase(tokens: list[str], phrases: tuple[_Phrase, ...]) -> bool:
    return any(_has_phrase(tokens, phrase) for phrase in phrases)


def _ratio_match(values: list[str], matcher: Callable[[str], bool]) -> float:
    if not values:
        return 0.0
    sample = values[:1000]
    matched = sum(1 for value in sample if matcher(value))
    return matched / len(sample)


def _looks_phone(value: str) -> bool:
    if not _PHONE_RE.fullmatch(value):
        return False
    digits = sum(ch.isdigit() for ch in value)
    return 10 <= digits <= 13


def detect_sensitivity(
    name: str, inferred_type: ColumnType, values: list[CellValue]
) -> tuple[Sensitivity, str | None]:
    """Classify a column locally from its header and a sample of values."""
    tokens = normalize_header(name)
    for reason, phrases in _NAME_RULES:
        if _has_any_phrase(tokens, phrases):
            return Sensitivity.SENSITIVE, reason
    if tokens == ["name"]:
        return Sensitivity.SENSITIVE, "personal name"

    non_null = [v for v in values if v is not None]
    rendered = [stringify(v).strip() for v in non_null[:1000]]
    sample = [text for text in rendered if text]

    if _ratio_match(sample, lambda s: bool(_EMAIL_RE.fullmatch(s))) >= 0.8:
        return Sensitivity.SENSITIVE, "email address values"
    if (
        _ratio_match(sample, lambda s: bool(_PAN_RE.fullmatch(s) or _AADHAAR_RE.fullmatch(s)))
        >= 0.8
    ):
        return Sensitivity.SENSITIVE, "national identifier values"
    if _ratio_match(sample, lambda s: bool(_CARD_RE.fullmatch(s))) >= 0.8:
        return Sensitivity.SENSITIVE, "payment card values"
    if _ratio_match(sample, _looks_phone) >= 0.8:
        return Sensitivity.SENSITIVE, "phone number values"

    if inferred_type == ColumnType.STRING and non_null:
        lengths = [len(str(v)) for v in non_null]
        avg_length = sum(lengths) / len(lengths)
        if _has_any_phrase(tokens, _FREE_TEXT_PHRASES) or avg_length >= 80:
            return Sensitivity.NEEDS_REVIEW, "free text column"
    return Sensitivity.NONE, None


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def build_column(
    name: str,
    ordinal: int,
    raw_values: list[CellValue],
    *,
    parse_strings: bool,
) -> ParsedColumn:
    """Infer type, profile and classify one column.

    ``parse_strings=True`` is used for CSV where every cell starts as text;
    otherwise Excel-style Python values are expected. Missing values are those
    already normalised to ``None`` by the caller.
    """
    inferred_type, values = (
        _convert_string_column(raw_values) if parse_strings else _convert_native_column(raw_values)
    )
    row_count = len(values)
    null_count = sum(1 for v in values if v is None)
    distinct_count = len({v for v in values if v is not None})

    is_candidate_key = (
        row_count > 0
        and null_count == 0
        and distinct_count == row_count
        and inferred_type not in {ColumnType.MIXED, ColumnType.EMPTY}
    )

    if is_candidate_key:
        role = "key"
    elif inferred_type in {ColumnType.INTEGER, ColumnType.DECIMAL}:
        role = "measure"
    else:
        role = "attribute"

    if inferred_type in {ColumnType.INTEGER, ColumnType.DECIMAL}:
        allowed = ["min", "max"] if role == "key" else ["sum", "mean", "median", "min", "max"]
    elif inferred_type in {ColumnType.DATE, ColumnType.DATETIME}:
        allowed = ["min", "max"]
    else:
        allowed = []

    sensitivity, reason = detect_sensitivity(name, inferred_type, values)

    return ParsedColumn(
        name=name,
        ordinal=ordinal,
        inferred_type=inferred_type,
        values=values,
        nullable=null_count > 0,
        null_count=null_count,
        distinct_count=distinct_count,
        is_candidate_key=is_candidate_key,
        role=role,
        allowed_aggregations=allowed,
        stats=_column_stats(inferred_type, values),
        sensitivity=sensitivity,
        sensitivity_reason=reason,
    )


def decimal_scale(values: list[CellValue]) -> int:
    """Largest number of fractional digits across Decimal values (for Parquet)."""
    scale = 0
    for value in values:
        if isinstance(value, Decimal):
            exponent = value.as_tuple().exponent
            if isinstance(exponent, int) and exponent < 0:
                scale = max(scale, -exponent)
    return scale
