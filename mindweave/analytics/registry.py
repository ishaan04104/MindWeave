"""Allowlisted analytics operations: fixed Python functions, never eval/exec.

Every aggregation, comparison and chart rule the plan can request is declared
here. The Pandas engine dispatches through these tables; anything not present
is rejected during plan validation. Null semantics are explicit:

- comparisons (except ``is_null``/``not_null``) never match null values;
- ``count`` counts non-null values and ``nunique`` counts distinct non-null values;
- ``sum`` returns null for an all-null group (matching SQL ``SUM``);
- ``std``/``var`` use sample statistics (``ddof=1``), so single-row groups are null.
"""

from __future__ import annotations

import math
import operator
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, localcontext
from typing import Any

import pandas as pd

from mindweave.analytics.plan import Aggregation, ChartSpec, Comparison, ValueType
from mindweave.analytics.rounding import (
    DECIMAL_PRECISION,
    quantize_decimal,
    round_float,
)

NUMERIC_TYPES = frozenset({ValueType.INTEGER, ValueType.NUMBER, ValueType.DECIMAL})
ORDERED_TYPES = frozenset(
    {
        ValueType.INTEGER,
        ValueType.NUMBER,
        ValueType.DECIMAL,
        ValueType.DATE,
        ValueType.DATETIME,
        ValueType.STRING,
    }
)
USABLE_TYPES = frozenset(
    {
        ValueType.INTEGER,
        ValueType.NUMBER,
        ValueType.DECIMAL,
        ValueType.BOOLEAN,
        ValueType.DATE,
        ValueType.DATETIME,
        ValueType.STRING,
    }
)

AggregateFunc = Callable[[Any, ValueType], Any]


def is_missing_scalar(value: Any) -> bool:
    """True for None/NaN/NaT/NA/Decimal NaN without failing on non-scalars."""
    if value is None or value is pd.NA or value is pd.NaT:
        return True
    if isinstance(value, float):
        return math.isnan(value)
    if isinstance(value, Decimal):
        return value.is_nan()
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):
        return False


def _present_values(series: Any) -> list[Any]:
    values: list[Any] = series.tolist()
    return [value for value in values if not is_missing_scalar(value)]


# ---------------------------------------------------------------------------
# Aggregations
# ---------------------------------------------------------------------------


def _decimal_sum(values: list[Decimal]) -> Decimal:
    with localcontext() as ctx:
        ctx.prec = DECIMAL_PRECISION
        return sum(values, Decimal(0))


def _agg_sum(series: Any, value_type: ValueType) -> Any:
    if value_type is ValueType.DECIMAL:
        values = _present_values(series)
        if not values:
            return None
        return quantize_decimal(_decimal_sum(values))
    return series.sum(min_count=1)


def _agg_mean(series: Any, value_type: ValueType) -> Any:
    if value_type is ValueType.DECIMAL:
        values = _present_values(series)
        if not values:
            return None
        with localcontext() as ctx:
            ctx.prec = DECIMAL_PRECISION
            mean = _decimal_sum(values) / Decimal(len(values))
        return quantize_decimal(mean)
    result = series.mean(skipna=True)
    if is_missing_scalar(result):
        return None
    return round_float(float(result))


def _agg_median(series: Any, value_type: ValueType) -> Any:
    if value_type is ValueType.DECIMAL:
        values = sorted(_present_values(series))
        if not values:
            return None
        middle = len(values) // 2
        if len(values) % 2:
            return quantize_decimal(values[middle])
        with localcontext() as ctx:
            ctx.prec = DECIMAL_PRECISION
            median = (values[middle - 1] + values[middle]) / Decimal(2)
        return quantize_decimal(median)
    result = series.median(skipna=True)
    if is_missing_scalar(result):
        return None
    return round_float(float(result))


def _numeric_series(series: Any, value_type: ValueType) -> Any:
    if value_type is ValueType.DECIMAL:
        return series.astype("float64")
    return series.astype("float64")


def _agg_std(series: Any, value_type: ValueType) -> Any:
    result = _numeric_series(series, value_type).std(ddof=1, skipna=True)
    if is_missing_scalar(result):
        return None
    return round_float(float(result))


def _agg_var(series: Any, value_type: ValueType) -> Any:
    result = _numeric_series(series, value_type).var(ddof=1, skipna=True)
    if is_missing_scalar(result):
        return None
    return round_float(float(result))


def _agg_min(series: Any, value_type: ValueType) -> Any:
    result = series.min(skipna=True)
    return None if is_missing_scalar(result) else result


def _agg_max(series: Any, value_type: ValueType) -> Any:
    result = series.max(skipna=True)
    return None if is_missing_scalar(result) else result


def _agg_count(series: Any, value_type: ValueType) -> Any:
    return int(series.count())


def _agg_nunique(series: Any, value_type: ValueType) -> Any:
    return int(series.nunique(dropna=True))


@dataclass(frozen=True, slots=True)
class AggregationSpec:
    name: Aggregation
    func: AggregateFunc
    input_types: frozenset[ValueType]

    def result_type(self, input_type: ValueType) -> ValueType:
        if self.name in {"count", "nunique"}:
            return ValueType.INTEGER
        if self.name in {"std", "var"}:
            return ValueType.NUMBER
        if self.name in {"mean", "median"}:
            return ValueType.DECIMAL if input_type is ValueType.DECIMAL else ValueType.NUMBER
        return input_type  # sum, min, max keep the input type


_MIN_MAX_TYPES = NUMERIC_TYPES | {ValueType.DATE, ValueType.DATETIME, ValueType.STRING}

AGGREGATIONS: Mapping[str, AggregationSpec] = {
    spec.name: spec
    for spec in (
        AggregationSpec("sum", _agg_sum, NUMERIC_TYPES),
        AggregationSpec("mean", _agg_mean, NUMERIC_TYPES),
        AggregationSpec("median", _agg_median, NUMERIC_TYPES),
        AggregationSpec("std", _agg_std, NUMERIC_TYPES),
        AggregationSpec("var", _agg_var, NUMERIC_TYPES),
        AggregationSpec("min", _agg_min, _MIN_MAX_TYPES),
        AggregationSpec("max", _agg_max, _MIN_MAX_TYPES),
        AggregationSpec("count", _agg_count, USABLE_TYPES),
        AggregationSpec("nunique", _agg_nunique, USABLE_TYPES),
    )
}


# ---------------------------------------------------------------------------
# Filter operand coercion and comparisons
# ---------------------------------------------------------------------------


def coerce_filter_operand(value: Any, value_type: ValueType) -> Any:
    """Coerce a validated JSON scalar to the column's Python type or raise ValueError."""
    if value_type is ValueType.INTEGER:
        if isinstance(value, bool) or not isinstance(value, int):
            msg = "expected a whole number"
            raise ValueError(msg)
        return value
    if value_type is ValueType.NUMBER:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            msg = "expected a number"
            raise ValueError(msg)
        number = float(value)
        if not math.isfinite(number):
            msg = "expected a finite number"
            raise ValueError(msg)
        return number
    if value_type is ValueType.DECIMAL:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            msg = "expected a number"
            raise ValueError(msg)
        if isinstance(value, float) and not math.isfinite(value):
            msg = "expected a finite number"
            raise ValueError(msg)
        return Decimal(str(value))
    if value_type is ValueType.BOOLEAN:
        if not isinstance(value, bool):
            msg = "expected true or false"
            raise ValueError(msg)
        return value
    if value_type is ValueType.DATE:
        if not isinstance(value, str):
            msg = "expected an ISO date string (YYYY-MM-DD)"
            raise ValueError(msg)
        try:
            return date.fromisoformat(value)
        except ValueError as exc:
            msg = "expected an ISO date string (YYYY-MM-DD)"
            raise ValueError(msg) from exc
    if value_type is ValueType.DATETIME:
        if not isinstance(value, str):
            msg = "expected an ISO date-time string"
            raise ValueError(msg)
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            msg = "expected an ISO date-time string"
            raise ValueError(msg) from exc
        return pd.Timestamp(parsed)
    if value_type is ValueType.STRING:
        if not isinstance(value, str):
            msg = "expected a string"
            raise ValueError(msg)
        return value
    msg = f"values of type {value_type.value} cannot be filtered"
    raise ValueError(msg)


_COMPARATORS: Mapping[str, Callable[[Any, Any], Any]] = {
    "eq": operator.eq,
    "ne": operator.ne,
    "gt": operator.gt,
    "gte": operator.ge,
    "lt": operator.lt,
    "lte": operator.le,
}


def apply_comparison(series: Any, cmp: Comparison, operand: Any) -> Any:
    """Return a boolean mask for one allowlisted comparison (nulls never match)."""
    if cmp == "is_null":
        return series.isna()
    if cmp == "not_null":
        return series.notna()
    present = series.notna()
    if cmp in {"in", "not_in"}:
        inside = series.isin(list(operand)).fillna(False) & present
        return inside if cmp == "in" else (~inside) & present
    comparator = _COMPARATORS[cmp]
    result = comparator(series, operand)
    if not hasattr(result, "fillna"):
        # Scalar comparison fallback (should not happen for pandas Series).
        return pd.Series(bool(result) and not is_missing_scalar(series), index=series.index)
    return result.fillna(False) & present


# ---------------------------------------------------------------------------
# Chart validation
# ---------------------------------------------------------------------------


def validate_chart(chart: ChartSpec, schema: Mapping[str, ValueType]) -> None:
    """Fail if the chart spec names columns that do not fit the result schema."""
    if chart.x not in schema:
        msg = f"chart x column '{chart.x}' is not in the result"
        raise ValueError(msg)
    if chart.y not in schema:
        msg = f"chart y column '{chart.y}' is not in the result"
        raise ValueError(msg)
    x_type = schema[chart.x]
    y_type = schema[chart.y]
    if x_type not in USABLE_TYPES:
        msg = f"chart x column '{chart.x}' has unsupported type {x_type.value}"
        raise ValueError(msg)
    if y_type not in NUMERIC_TYPES:
        msg = f"chart y column '{chart.y}' must be numeric, not {y_type.value}"
        raise ValueError(msg)
    if chart.type == "scatter" and x_type not in NUMERIC_TYPES:
        msg = f"scatter chart x column '{chart.x}' must be numeric"
        raise ValueError(msg)
