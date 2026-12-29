"""Workspace-scoped, allowlisted Pandas plan execution.

The service deliberately has no path for model-generated Python, expressions,
SQL or arbitrary Pandas calls. A validated discriminated-union plan is mapped
one operation at a time to fixed handlers in ``mindweave.analytics.registry``.
Every table and relationship is resolved again at this boundary, because a
caller-supplied id or name is never a permission grant.
"""

from __future__ import annotations

import math
import time
from collections.abc import Mapping
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pandas as pd
import pyarrow.parquet as pq
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from mindweave.analytics.errors import (
    AnalyticsTargetNotFound,
    PlanDataError,
    PlanLimitError,
    PlanValidationError,
)
from mindweave.analytics.plan import (
    AnalyticsPlan,
    FilterStep,
    GroupByStep,
    JoinStep,
    LimitStep,
    SelectStep,
    SortStep,
    ValueType,
)
from mindweave.analytics.registry import (
    AGGREGATIONS,
    USABLE_TYPES,
    apply_comparison,
    coerce_filter_operand,
    is_missing_scalar,
    validate_chart,
)
from mindweave.analytics.rounding import decimal_to_str
from mindweave.backend.config import Settings
from mindweave.backend.models import (
    Dataset,
    DatasetStatus,
    DatasetTable,
    DatasetVersion,
    TableRelationship,
)
from mindweave.backend.schemas.analytics import AnalyticsResult
from mindweave.ingestion.relationships import Cardinality, JoinType, RelationshipStatus
from mindweave.ingestion.storage import resolve_storage_path
from mindweave.ingestion.types import ColumnType

_ACTIVE_STATUSES = (DatasetStatus.READY, DatasetStatus.NEEDS_REVIEW)
_JOIN_TYPE_INVERSE = {
    JoinType.LEFT: JoinType.RIGHT,
    JoinType.RIGHT: JoinType.LEFT,
    JoinType.INNER: JoinType.INNER,
    JoinType.FULL: JoinType.FULL,
}
_CARDINALITY_INVERSE = {
    Cardinality.ONE_TO_ONE: Cardinality.ONE_TO_ONE,
    Cardinality.MANY_TO_ONE: Cardinality.ONE_TO_MANY,
    Cardinality.ONE_TO_MANY: Cardinality.MANY_TO_ONE,
    Cardinality.MANY_TO_MANY: Cardinality.MANY_TO_MANY,
}


def _value_type(column_type: ColumnType) -> ValueType:
    mapping = {
        ColumnType.INTEGER: ValueType.INTEGER,
        ColumnType.DECIMAL: ValueType.DECIMAL,
        ColumnType.BOOLEAN: ValueType.BOOLEAN,
        ColumnType.DATE: ValueType.DATE,
        ColumnType.DATETIME: ValueType.DATETIME,
        ColumnType.STRING: ValueType.STRING,
        ColumnType.MIXED: ValueType.MIXED,
        ColumnType.EMPTY: ValueType.EMPTY,
    }
    return mapping[column_type]


def _active_tables(db: Session, workspace_id: UUID) -> list[DatasetTable]:
    stmt = (
        select(DatasetTable)
        .join(DatasetVersion, DatasetTable.version_id == DatasetVersion.id)
        .join(Dataset, DatasetVersion.dataset_id == Dataset.id)
        .where(
            Dataset.workspace_id == workspace_id,
            DatasetVersion.version == Dataset.version,
            DatasetVersion.status.in_(_ACTIVE_STATUSES),
        )
    )
    return list(db.scalars(stmt))


def _find_source(tables: list[DatasetTable], dataset_name: str, table_name: str) -> DatasetTable:
    matches = [
        table
        for table in tables
        if table.version.dataset.name.casefold() == dataset_name.casefold()
        and table.name.casefold() == table_name.casefold()
    ]
    if not matches:
        raise AnalyticsTargetNotFound(
            f"Active source table '{dataset_name}.{table_name}' was not found"
        )
    if len(matches) > 1:
        raise PlanValidationError(f"Source table '{dataset_name}.{table_name}' is ambiguous")
    if matches[0].kind.value != "data":
        raise PlanValidationError("Analytics can only execute against data tables")
    return matches[0]


def _read_table(storage_root: Path, table: DatasetTable) -> pd.DataFrame:
    path = resolve_storage_path(storage_root, table.parquet_path)
    try:
        return pq.read_table(str(path)).to_pandas()
    except (OSError, ValueError, RuntimeError) as exc:
        raise PlanDataError(f"Unable to read stored data for table '{table.name}'") from exc


def _initial_schema(table: DatasetTable) -> dict[str, ValueType]:
    return {column.name: _value_type(column.inferred_type) for column in table.columns}


def _ensure_columns(schema: Mapping[str, ValueType], columns: list[str], context: str) -> None:
    missing = sorted(set(columns) - set(schema))
    if missing:
        raise PlanValidationError(f"{context} names unknown column(s): {', '.join(missing)}")
    unusable = sorted(column for column in columns if schema[column] not in USABLE_TYPES)
    if unusable:
        raise PlanValidationError(f"{context} uses unsupported column(s): {', '.join(unusable)}")


def _ensure_bound(frame: pd.DataFrame, settings: Settings, *, input_rows: bool = False) -> None:
    row_limit = (
        settings.analytics_max_input_rows
        if input_rows
        else settings.analytics_max_intermediate_rows
    )
    if len(frame.index) > row_limit:
        raise PlanLimitError(f"Analytics row limit exceeded ({row_limit:,} rows)")
    memory = int(frame.memory_usage(index=True, deep=True).sum())
    max_bytes = settings.analytics_max_memory_mb * 1024 * 1024
    if memory > max_bytes:
        raise PlanLimitError(
            f"Analytics memory limit exceeded ({settings.analytics_max_memory_mb} MB)"
        )


def _ensure_result_bound(frame: pd.DataFrame, settings: Settings) -> None:
    if len(frame.index) > settings.analytics_max_result_rows:
        raise PlanLimitError(
            f"Analytics result exceeds {settings.analytics_max_result_rows:,} rows"
        )
    _ensure_bound(frame, settings)


def _normalise_value(value: Any) -> Any:
    if is_missing_scalar(value):
        return None
    if isinstance(value, Decimal):
        return decimal_to_str(value)
    if isinstance(value, (pd.Timestamp, datetime, date)):
        return value.isoformat()
    if isinstance(value, (float,)) and not math.isfinite(value):
        return None
    item = getattr(value, "item", None)
    if callable(item):
        try:
            return _normalise_value(item())
        except (ValueError, TypeError):
            pass
    return value


def _records(frame: pd.DataFrame) -> list[dict[str, Any]]:
    return [
        {str(column): _normalise_value(value) for column, value in row.items()}
        for row in frame.to_dict(orient="records")
    ]


def _column_public(schema: Mapping[str, ValueType]) -> list[dict[str, str]]:
    return [{"name": name, "type": value_type.value} for name, value_type in schema.items()]


def _relationship_for_step(
    db: Session,
    workspace_id: UUID,
    relationship_id: UUID,
    current_table_id: UUID,
    active_ids: set[UUID],
) -> tuple[TableRelationship, bool, Cardinality, JoinType]:
    row = db.scalar(
        select(TableRelationship)
        .where(
            TableRelationship.id == relationship_id,
            TableRelationship.workspace_id == workspace_id,
        )
        .options(
            joinedload(TableRelationship.from_table),
            joinedload(TableRelationship.to_table),
        )
    )
    if row is None or row.from_table_id not in active_ids or row.to_table_id not in active_ids:
        raise AnalyticsTargetNotFound(
            "Approved relationship was not found in the active workspace schema"
        )
    if row.status is not RelationshipStatus.APPROVED:
        raise PlanValidationError("Analytics may use approved relationships only")
    if row.cardinality is Cardinality.MANY_TO_MANY:
        raise PlanDataError("Many-to-many relationships are rejected by the analytics engine")
    if row.from_table_id == current_table_id:
        return row, True, row.cardinality, row.join_type
    if row.to_table_id == current_table_id:
        return (
            row,
            False,
            _CARDINALITY_INVERSE[row.cardinality],
            _JOIN_TYPE_INVERSE[row.join_type],
        )
    raise PlanValidationError("Join relationship does not connect to the current table")


def _execute_join(
    frame: pd.DataFrame,
    schema: dict[str, ValueType],
    table: DatasetTable,
    step: JoinStep,
    relationship: TableRelationship,
    forward: bool,
    effective_cardinality: Cardinality,
    effective_join_type: JoinType,
    storage_root: Path,
    settings: Settings,
) -> tuple[pd.DataFrame, dict[str, ValueType], DatasetTable, dict[str, Any]]:
    if step.how is not relationship.join_type and (
        forward or step.how is not relationship.join_type
    ):
        raise PlanValidationError(
            f"Join type must match the approved relationship ({relationship.join_type.value})"
        )
    if step.validation is not effective_cardinality:
        raise PlanValidationError(
            f"Join validation must be {effective_cardinality.value}, not {step.validation.value}"
        )
    if forward:
        left_columns = list(relationship.from_columns)
        right_columns = list(relationship.to_columns)
        target = relationship.to_table
    else:
        left_columns = list(relationship.to_columns)
        right_columns = list(relationship.from_columns)
        target = relationship.from_table
    _ensure_columns(schema, left_columns, "join")
    target_schema = _initial_schema(target)
    _ensure_columns(target_schema, right_columns, "join")
    if any(column in frame.columns for column in target_schema if column not in right_columns):
        collisions = sorted(set(frame.columns) & set(target_schema) - set(right_columns))
        if collisions:
            raise PlanValidationError(
                f"Join would overwrite existing column(s): {', '.join(collisions)}"
            )
    right_frame = _read_table(storage_root, target)
    _ensure_bound(right_frame, settings, input_rows=True)
    if frame[left_columns].isna().any().any() or right_frame[right_columns].isna().any().any():
        raise PlanDataError("Join keys must not contain null values")
    try:
        merged = frame.merge(
            right_frame,
            left_on=left_columns,
            right_on=right_columns,
            how=effective_join_type.value,
            validate=effective_cardinality.value,
            indicator="__mindweave_merge__",
            sort=False,
        )
    except (KeyError, ValueError) as exc:
        raise PlanDataError("Join failed cardinality validation") from exc
    unmatched = 0
    if "__mindweave_merge__" in merged.columns:
        unmatched = int((merged["__mindweave_merge__"] != "both").sum())
        merged = merged.drop(columns=["__mindweave_merge__"])
    if left_columns != right_columns:
        merged = merged.drop(columns=[column for column in right_columns if column in merged])
    merged_schema = dict(schema)
    for name, value_type in target_schema.items():
        if name not in right_columns:
            merged_schema[name] = value_type
    _ensure_bound(merged, settings)
    return (
        merged,
        merged_schema,
        target,
        {
            "relationship_id": str(relationship.id),
            "how": effective_join_type.value,
            "input_rows": len(frame.index),
            "output_rows": len(merged.index),
            "unmatched_rows": unmatched,
        },
    )


def _execute_group_by(
    frame: pd.DataFrame, schema: dict[str, ValueType], step: GroupByStep
) -> tuple[pd.DataFrame, dict[str, ValueType]]:
    _ensure_columns(schema, step.keys, "group_by")
    named: dict[str, Any] = {}
    result_schema = {key: schema[key] for key in step.keys}
    for metric in step.metrics:
        if metric.col not in schema:
            raise PlanValidationError(f"group_by metric names unknown column '{metric.col}'")
        spec = AGGREGATIONS[metric.fn]
        if schema[metric.col] not in spec.input_types:
            raise PlanValidationError(
                f"{metric.fn} cannot be applied to {schema[metric.col].value} column '{metric.col}'"
            )
        aggregate: Any = lambda series, input_type=schema[metric.col], aggregate_spec=spec: (  # noqa: E731
            aggregate_spec.func(series, input_type)
        )
        named[metric.as_] = pd.NamedAgg(
            column=metric.col,
            aggfunc=aggregate,
        )
        result_schema[metric.as_] = spec.result_type(schema[metric.col])
    try:
        result = frame.groupby(step.keys, as_index=False, dropna=False, sort=False).agg(**named)
    except (KeyError, TypeError, ValueError) as exc:
        raise PlanDataError("Group-by execution failed") from exc
    return result, result_schema


def _execute_filter(
    frame: pd.DataFrame, schema: dict[str, ValueType], step: FilterStep
) -> pd.DataFrame:
    _ensure_columns(schema, [step.col], "filter")
    try:
        if step.cmp in {"is_null", "not_null"}:
            operand = None
        elif step.cmp in {"in", "not_in"}:
            operand = [coerce_filter_operand(value, schema[step.col]) for value in step.value]
        else:
            operand = coerce_filter_operand(step.value, schema[step.col])
        return frame.loc[apply_comparison(frame[step.col], step.cmp, operand)].copy()
    except (TypeError, ValueError) as exc:
        raise PlanValidationError(f"Invalid filter for '{step.col}': {exc}") from exc


def execute_plan(
    db: Session,
    *,
    workspace_id: UUID,
    plan: AnalyticsPlan,
    storage_root: Path,
    settings: Settings,
) -> AnalyticsResult:
    """Validate against the active schema and execute a bounded Pandas plan."""
    started = datetime.now(UTC)
    timer_start = time.perf_counter()
    if len(plan.steps) > settings.analytics_max_steps:
        raise PlanLimitError(f"Analytics plan exceeds {settings.analytics_max_steps} steps")
    tables = _active_tables(db, workspace_id)
    source = _find_source(tables, plan.dataset, plan.source)
    frame = _read_table(storage_root, source)
    _ensure_bound(frame, settings, input_rows=True)
    schema = _initial_schema(source)
    active_ids = {table.id for table in tables}
    current_table = source
    joinable = True
    relationship_ids: list[UUID] = []
    join_stats: list[dict[str, Any]] = []

    for step in plan.steps:
        if isinstance(step, JoinStep):
            if not joinable:
                raise PlanValidationError(
                    "joins must occur before grouping, filtering, sorting, limiting or selecting"
                )
            relationship, forward, cardinality, join_type = _relationship_for_step(
                db, workspace_id, step.relationship, current_table.id, active_ids
            )
            frame, schema, current_table, join_stat = _execute_join(
                frame,
                schema,
                current_table,
                step,
                relationship,
                forward,
                cardinality,
                join_type,
                storage_root,
                settings,
            )
            relationship_ids.append(relationship.id)
            join_stats.append(join_stat)
        elif isinstance(step, GroupByStep):
            frame, schema = _execute_group_by(frame, schema, step)
            joinable = False
        elif isinstance(step, FilterStep):
            frame = _execute_filter(frame, schema, step)
            joinable = False
        elif isinstance(step, SortStep):
            _ensure_columns(schema, step.by, "sort")
            frame = frame.sort_values(
                by=step.by,
                ascending=step.ascending,
                na_position="last",
                kind="mergesort",
            ).reset_index(drop=True)
            joinable = False
        elif isinstance(step, LimitStep):
            frame = frame.head(step.rows).copy()
            joinable = False
        elif isinstance(step, SelectStep):
            _ensure_columns(schema, step.columns, "select")
            frame = frame.loc[:, step.columns].rename(columns=step.rename).copy()
            schema = {step.rename.get(column, column): schema[column] for column in step.columns}
            joinable = False
        _ensure_bound(frame, settings)

    _ensure_result_bound(frame, settings)
    if plan.chart is not None:
        try:
            validate_chart(plan.chart, schema)
        except ValueError as exc:
            raise PlanValidationError(str(exc)) from exc
    result = AnalyticsResult(
        result_id=uuid4(),
        engine=plan.engine,
        dataset=plan.dataset,
        source=plan.source,
        source_version=source.version.version,
        relationship_ids=relationship_ids,
        columns=_column_public(schema),
        rows=_records(frame),
        row_count=len(frame.index),
        join_stats=join_stats,
        chart=plan.chart.model_dump(by_alias=True) if plan.chart else None,
        started_at=started,
        duration_ms=round((time.perf_counter() - timer_start) * 1000, 3),
    )
    return result
