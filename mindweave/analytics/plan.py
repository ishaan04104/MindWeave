"""Typed analytics plan contract (the guide's page-7 JSON plan).

A plan is a Pydantic discriminated union keyed by ``op``. Unknown fields,
wrong JSON types, conflicting aliases, invalid sort arrays or unbounded limits
are rejected before any data is read. Plans never contain Python code or
expressions: the engine maps each allowlisted operation to a fixed handler.
"""

from __future__ import annotations

import enum
import math
from typing import Annotated, Any, Literal, Self
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StringConstraints,
    field_validator,
    model_validator,
)

from mindweave.ingestion.relationships import Cardinality, JoinType

MAX_PLAN_STEPS = 20
MAX_GROUP_KEYS = 10
MAX_METRICS = 20
MAX_SORT_KEYS = 8
MAX_SELECT_COLUMNS = 200
MAX_FILTER_LIST = 100
MAX_LIMIT_ROWS = 100_000

ColumnRef = Annotated[str, StringConstraints(min_length=1, max_length=200)]
Alias = Annotated[
    str,
    StringConstraints(min_length=1, max_length=64, pattern=r"^[A-Za-z_][A-Za-z0-9_]*$"),
]

Aggregation = Literal["sum", "mean", "min", "max", "count", "nunique", "median", "std", "var"]
Comparison = Literal["eq", "ne", "gt", "gte", "lt", "lte", "in", "not_in", "is_null", "not_null"]
ChartType = Literal["bar", "horizontal_bar", "line", "area", "scatter"]
AggregationFn = Literal["sum", "mean", "min", "max", "count", "nunique", "median", "std", "var"]


class ValueType(enum.StrEnum):
    """Column type tracked through a plan (source types plus computed values)."""

    INTEGER = "integer"
    NUMBER = "number"  # floating-point results such as mean/std over integers
    DECIMAL = "decimal"
    BOOLEAN = "boolean"
    DATE = "date"
    DATETIME = "datetime"
    STRING = "string"
    MIXED = "mixed"
    EMPTY = "empty"


class AnalyticsModel(BaseModel):
    """Strict plan model: extra fields and type coercion are rejected."""

    model_config = ConfigDict(extra="forbid", serialize_by_alias=True)


class JoinStep(AnalyticsModel):
    """Join another table along an approved relationship."""

    op: Literal["join"]
    relationship: UUID = Field(
        strict=False,
        description="Id of an approved relationship from /schema-graph or /relationships",
    )
    how: JoinType = Field(
        description=(
            "Join type relative to the relationship's from side; must equal the approved join type"
        )
    )
    validation: Cardinality = Field(
        alias="validate",
        description="Must equal the relationship's approved cardinality",
    )


class Metric(AnalyticsModel):
    """One named aggregate in a group_by step."""

    fn: Aggregation
    col: ColumnRef
    as_: Alias = Field(alias="as")


class GroupByStep(AnalyticsModel):
    """Group rows by key columns and compute allowlisted aggregates."""

    op: Literal["group_by"]
    keys: list[ColumnRef] = Field(min_length=1, max_length=MAX_GROUP_KEYS)
    metrics: list[Metric] = Field(min_length=1, max_length=MAX_METRICS)

    @field_validator("keys")
    @classmethod
    def _unique_keys(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            msg = "group_by keys must be unique"
            raise ValueError(msg)
        return value

    @model_validator(mode="after")
    def _check_metric_aliases(self) -> Self:
        aliases = [metric.as_ for metric in self.metrics]
        if len(set(aliases)) != len(aliases):
            msg = "metric aliases must be unique"
            raise ValueError(msg)
        conflicts = sorted(set(aliases) & set(self.keys))
        if conflicts:
            msg = f"metric alias conflicts with group_by key(s): {', '.join(conflicts)}"
            raise ValueError(msg)
        return self


def _is_scalar(value: Any) -> bool:
    """JSON scalar accepted in filter values (null handled separately)."""
    if isinstance(value, bool):
        return True
    if isinstance(value, int):
        return True
    if isinstance(value, float):
        return math.isfinite(value)
    return isinstance(value, str)


class FilterStep(AnalyticsModel):
    """Keep rows where ``col <cmp> value`` is true (nulls never match comparisons)."""

    op: Literal["filter"]
    col: ColumnRef
    cmp: Comparison
    value: Any = None

    @model_validator(mode="after")
    def _check_value_shape(self) -> Self:
        if self.cmp in {"is_null", "not_null"}:
            if self.value is not None:
                msg = f"value must be omitted for '{self.cmp}'"
                raise ValueError(msg)
            return self
        if self.cmp in {"in", "not_in"}:
            if not isinstance(self.value, list) or not (1 <= len(self.value) <= MAX_FILTER_LIST):
                msg = f"value for '{self.cmp}' must be a list of 1 to {MAX_FILTER_LIST} scalars"
                raise ValueError(msg)
            if not all(_is_scalar(item) for item in self.value):
                msg = f"every value for '{self.cmp}' must be a finite scalar"
                raise ValueError(msg)
            return self
        if not _is_scalar(self.value):
            msg = f"value for '{self.cmp}' must be a scalar"
            raise ValueError(msg)
        return self


class SortStep(AnalyticsModel):
    """Sort rows by one or more columns; nulls are placed last."""

    op: Literal["sort"]
    by: list[ColumnRef] = Field(min_length=1, max_length=MAX_SORT_KEYS)
    ascending: list[StrictBool] = Field(min_length=1, max_length=MAX_SORT_KEYS)

    @model_validator(mode="after")
    def _check_sort_arrays(self) -> Self:
        if len(self.ascending) != len(self.by):
            msg = "ascending must contain exactly one boolean per column in by"
            raise ValueError(msg)
        if len(set(self.by)) != len(self.by):
            msg = "sort columns must be unique"
            raise ValueError(msg)
        return self


class LimitStep(AnalyticsModel):
    """Keep at most ``rows`` rows (bounded by the configured result/row limits)."""

    op: Literal["limit"]
    rows: StrictInt = Field(ge=1, le=MAX_LIMIT_ROWS)


class SelectStep(AnalyticsModel):
    """Project and optionally rename columns."""

    op: Literal["select"]
    columns: list[ColumnRef] = Field(min_length=1, max_length=MAX_SELECT_COLUMNS)
    rename: dict[ColumnRef, Alias] = Field(default_factory=dict, max_length=MAX_SELECT_COLUMNS)

    @model_validator(mode="after")
    def _check_projection(self) -> Self:
        if len(set(self.columns)) != len(self.columns):
            msg = "selected columns must be unique"
            raise ValueError(msg)
        unknown = sorted(set(self.rename) - set(self.columns))
        if unknown:
            msg = f"rename refers to unselected column(s): {', '.join(unknown)}"
            raise ValueError(msg)
        outputs = [self.rename.get(column, column) for column in self.columns]
        if len(set(outputs)) != len(outputs):
            msg = "column selection and renames produce duplicate output names"
            raise ValueError(msg)
        return self


PlanStep = Annotated[
    JoinStep | GroupByStep | FilterStep | SortStep | LimitStep | SelectStep,
    Field(discriminator="op"),
]


class ChartSpec(AnalyticsModel):
    """Presentation hint validated against the result columns; never changes values."""

    type: ChartType
    x: ColumnRef
    y: ColumnRef

    @model_validator(mode="after")
    def _distinct_axes(self) -> Self:
        if self.x == self.y:
            msg = "chart x and y must name different result columns"
            raise ValueError(msg)
        return self


class AnalyticsPlan(AnalyticsModel):
    """A validated analytics plan for one workspace dataset table."""

    engine: Literal["pandas"] = "pandas"
    dataset: str = Field(min_length=1, max_length=120)
    source: str = Field(min_length=1, max_length=120)
    steps: list[PlanStep] = Field(min_length=1, max_length=MAX_PLAN_STEPS)
    chart: ChartSpec | None = None
