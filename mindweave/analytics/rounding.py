"""Single rounding and formatting policy for analytics results.

The guide asks for one rounding rule applied identically by every engine. All
computed fractional values (means, medians, standard deviations, variances and
decimal aggregates) are quantised to six decimal places with ``ROUND_HALF_UP``;
exact integer results stay integers. Phase 05's SQL engine must reuse these
helpers so both backends emit the same numbers.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, localcontext

RESULT_DECIMAL_PLACES = 6
# Enough headroom to add values stored as decimal128(38, scale) without rounding.
DECIMAL_PRECISION = 60
_QUANTUM = Decimal(1).scaleb(-RESULT_DECIMAL_PLACES)


def quantize_decimal(value: Decimal) -> Decimal:
    """Round a Decimal to the shared result scale (half-up)."""
    if not value.is_finite():
        return value
    with localcontext() as ctx:
        ctx.prec = DECIMAL_PRECISION
        return value.quantize(_QUANTUM, rounding=ROUND_HALF_UP)


def round_float(value: float) -> float:
    """Round a finite float through Decimal so binary artefacts do not leak."""
    decimal_value = Decimal(str(value))
    if not decimal_value.is_finite():
        return value
    rounded = float(decimal_value.quantize(_QUANTUM, rounding=ROUND_HALF_UP))
    return 0.0 if rounded == 0 else rounded


def decimal_to_str(value: Decimal) -> str:
    """Canonical JSON string for a Decimal: fixed notation, no trailing zeros."""
    text = format(quantize_decimal(value), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    if text in {"", "-0"}:
        return "0"
    return text
