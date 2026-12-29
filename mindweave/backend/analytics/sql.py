"""Safe SQL compilation and DuckDB execution for the Phase 05 parity check.

The compiler accepts the same already-validated Phase 04 plan. It emits SQL
only from fixed operation handlers and quoted schema identifiers; user values
are bound parameters. The final statement is parsed with SQLGlot and must be a
single ``SELECT`` tree with no write, DDL, administrative or arbitrary-command
nodes.

DuckDB runs in an in-memory database and reads immutable Parquet files through
temporary views. The temporary views are implementation details; the exposed
query is read-only and never interpolates a user path or value.
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import duckdb
import pandas as pd
import sqlglot
from sqlalchemy.orm import Session
from sqlglot import exp

from mindweave.analytics.errors import PlanDataError, PlanLimitError, PlanValidationError
from mindweave.analytics.plan import (
    AnalyticsPlan,
    FilterStep,
    GroupByStep,
    JoinStep,
    SelectStep,
    ValueType,
)
from mindweave.analytics.registry import (
    AGGREGATIONS,
    coerce_filter_operand,
    validate_chart,
)
from mindweave.backend.analytics.service import (
    _active_tables,
    _column_public,
    _ensure_columns,
    _find_source,
    _initial_schema,
    _normalise_value,
    _records,
    _relationship_for_step,
)
from mindweave.backend.config import Settings
from mindweave.backend.models import DatasetTable, TableRelationship
from mindweave.backend.schemas.analytics import AnalyticsResult
from mindweave.ingestion.relationships import Cardinality, JoinType
from mindweave.ingestion.storage import resolve_storage_path


@dataclass(frozen=True, slots=True)
class SQLJoin:
    """Metadata needed to report a generated relationship step."""

    relationship_id: UUID
    how: JoinType
    input_rows: int
    output_rows: int
    unmatched_rows: int


@dataclass(slots=True)
class CompiledSQLPlan:
    """SQL text, bound values and the result schema produced by compilation."""

    sql: str
    parameters: list[Any]
    schema: dict[str, ValueType]
    source: DatasetTable
    relationship_ids: list[UUID]
    views: dict[str, Path]
    joins: list[SQLJoin]


def quote_identifier(identifier: str) -> str:
    """Quote an SQL identifier; this is not a value interpolation mechanism."""
    return '"' + identifier.replace('"', '""') + '"'


def quote_string(value: str) -> str:
    """Quote a server-resolved SQL string literal."""
    return "'" + value.replace("'", "''") + "'"


def _view_name(table: DatasetTable) -> str:
    return f"mw_table_{table.id.hex}"


def _cte_name(index: int) -> str:
    return f"mw_step_{index}"


def _with_ctes(ctes: list[tuple[str, str]], select_sql: str) -> str:
    if not ctes:
        return select_sql
    definitions = ", ".join(f"{quote_identifier(name)} AS ({body})" for name, body in ctes)
    return f"WITH {definitions} {select_sql}"


def _sql_comparison(cmp: str) -> str:
    return {
        "eq": "=",
        "ne": "<>",
        "gt": ">",
        "gte": ">=",
        "lt": "<",
        "lte": "<=",
    }[cmp]


def _parameter_value(value: Any) -> Any:
    if isinstance(value, pd.Timestamp):
        return value.to_pydatetime()
    return _normalise_value(value)


def _validate_generated_sql(sql: str, max_bytes: int) -> None:
    if len(sql.encode("utf-8")) > max_bytes:
        raise PlanLimitError(f"Generated SQL exceeds {max_bytes:,} bytes")
    if ";" in sql:
        raise PlanValidationError("Generated SQL must contain one statement")
    try:
        tree = sqlglot.parse_one(sql, read="duckdb")
    except sqlglot.errors.ParseError as exc:
        raise PlanValidationError("Generated SQL failed policy parsing") from exc
    if not isinstance(tree, exp.Select):
        raise PlanValidationError("Only SELECT statements are permitted")
    forbidden = (
        exp.Insert,
        exp.Update,
        exp.Delete,
        exp.Create,
        exp.Drop,
        exp.Command,
        exp.Copy,
        exp.Execute,
        exp.Set,
        exp.Pragma,
        exp.Transaction,
    )
    if any(isinstance(node, forbidden) for node in tree.walk()):
        raise PlanValidationError("Generated SQL contains a forbidden statement")


def _validate_join_type(
    step: JoinStep, relationship: TableRelationship, cardinality: Cardinality
) -> None:
    if step.how is not relationship.join_type:
        raise PlanValidationError(
            f"Join type must match the approved relationship ({relationship.join_type.value})"
        )
    if step.validation is not cardinality:
        raise PlanValidationError(
            f"Join validation must be {cardinality.value}, not {step.validation.value}"
        )


def compile_sql_plan(
    db: Session,
    *,
    workspace_id: UUID,
    plan: AnalyticsPlan,
    settings: Settings,
) -> CompiledSQLPlan:
    """Compile a validated plan into one parameterised, read-only SELECT."""
    if len(plan.steps) > settings.analytics_max_steps:
        raise PlanLimitError(f"Analytics plan exceeds {settings.analytics_max_steps} steps")
    tables = _active_tables(db, workspace_id)
    source = _find_source(tables, plan.dataset, plan.source)
    schema = _initial_schema(source)
    active_ids = {table.id for table in tables}
    current_table = source
    current_ref = _view_name(source)
    views = {current_ref: resolve_storage_path(settings.storage_dir, source.parquet_path)}
    ctes: list[tuple[str, str]] = []
    parameters: list[Any] = []
    relationship_ids: list[UUID] = []
    joins: list[SQLJoin] = []
    joinable = True

    for step_index, step in enumerate(plan.steps):
        name = _cte_name(step_index)
        if isinstance(step, JoinStep):
            if not joinable:
                raise PlanValidationError(
                    "joins must occur before grouping, filtering, sorting, limiting or selecting"
                )
            relationship, forward, cardinality, effective_how = _relationship_for_step(
                db, workspace_id, step.relationship, current_table.id, active_ids
            )
            _validate_join_type(step, relationship, cardinality)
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
            collisions = sorted(set(schema) & set(target_schema) - set(right_columns))
            if collisions:
                raise PlanValidationError(
                    f"Join would overwrite existing column(s): {', '.join(collisions)}"
                )
            target_view = _view_name(target)
            views[target_view] = resolve_storage_path(settings.storage_dir, target.parquet_path)
            predicates = " AND ".join(
                f"l.{quote_identifier(left)} = r.{quote_identifier(right)}"
                for left, right in zip(left_columns, right_columns, strict=True)
            )
            additions = [
                f"r.{quote_identifier(column)} AS {quote_identifier(column)}"
                for column in target_schema
                if column not in right_columns
            ]
            selection = "l.*" + (", " + ", ".join(additions) if additions else "")
            body = (
                f"SELECT {selection} FROM {quote_identifier(current_ref)} AS l "
                f"{effective_how.value.upper()} JOIN {quote_identifier(target_view)} AS r "
                f"ON {predicates}"
            )
            ctes.append((name, body))
            current_ref = name
            merged_schema = dict(schema)
            for column, value_type in target_schema.items():
                if column not in right_columns:
                    merged_schema[column] = value_type
            schema = merged_schema
            current_table = target
            relationship_ids.append(relationship.id)
            joins.append(
                SQLJoin(
                    relationship_id=relationship.id,
                    how=effective_how,
                    input_rows=0,
                    output_rows=0,
                    unmatched_rows=0,
                )
            )
        elif isinstance(step, GroupByStep):
            _ensure_columns(schema, step.keys, "group_by")
            expressions: list[str] = [quote_identifier(key) for key in step.keys]
            result_schema = {key: schema[key] for key in step.keys}
            for metric in step.metrics:
                if metric.col not in schema:
                    raise PlanValidationError(
                        f"group_by metric names unknown column '{metric.col}'"
                    )
                spec = AGGREGATIONS[metric.fn]
                input_type = schema[metric.col]
                if input_type not in spec.input_types:
                    raise PlanValidationError(
                        f"{metric.fn} cannot be applied to {input_type.value} column '{metric.col}'"
                    )
                function = {
                    "sum": "SUM",
                    "mean": "AVG",
                    "min": "MIN",
                    "max": "MAX",
                    "count": "COUNT",
                    "nunique": "COUNT(DISTINCT",
                    "median": "MEDIAN",
                    "std": "STDDEV_SAMP",
                    "var": "VAR_SAMP",
                }[metric.fn]
                column = quote_identifier(metric.col)
                if metric.fn == "nunique":
                    expression = f"COUNT(DISTINCT {column})"
                else:
                    expression = f"{function}({column})"
                expressions.append(f"{expression} AS {quote_identifier(metric.as_)}")
                result_schema[metric.as_] = spec.result_type(input_type)
            body = (
                f"SELECT {', '.join(expressions)} FROM {quote_identifier(current_ref)} "
                f"GROUP BY {', '.join(quote_identifier(key) for key in step.keys)}"
            )
            ctes.append((name, body))
            current_ref = name
            schema = result_schema
            joinable = False
        elif isinstance(step, FilterStep):
            _ensure_columns(schema, [step.col], "filter")
            column = quote_identifier(step.col)
            if step.cmp == "is_null":
                predicate = f"{column} IS NULL"
            elif step.cmp == "not_null":
                predicate = f"{column} IS NOT NULL"
            elif step.cmp in {"in", "not_in"}:
                values = [coerce_filter_operand(value, schema[step.col]) for value in step.value]
                parameters.extend(_parameter_value(value) for value in values)
                placeholders = ", ".join("?" for _ in values)
                operator = "IN" if step.cmp == "in" else "NOT IN"
                predicate = f"{column} IS NOT NULL AND {column} {operator} ({placeholders})"
            else:
                value = coerce_filter_operand(step.value, schema[step.col])
                parameters.append(_parameter_value(value))
                predicate = f"{column} IS NOT NULL AND {column} {_sql_comparison(step.cmp)} ?"
            ctes.append((name, f"SELECT * FROM {quote_identifier(current_ref)} WHERE {predicate}"))
            current_ref = name
            joinable = False
        elif step.op == "sort":
            _ensure_columns(schema, step.by, "sort")
            order = ", ".join(
                f"{quote_identifier(column)} {'ASC' if ascending else 'DESC'} NULLS LAST"
                for column, ascending in zip(step.by, step.ascending, strict=True)
            )
            ctes.append(
                (
                    name,
                    f"SELECT * FROM {quote_identifier(current_ref)} ORDER BY {order}",
                )
            )
            current_ref = name
            joinable = False
        elif step.op == "limit":
            ctes.append(
                (
                    name,
                    f"SELECT * FROM {quote_identifier(current_ref)} LIMIT {step.rows}",
                )
            )
            current_ref = name
            joinable = False
        elif isinstance(step, SelectStep):
            _ensure_columns(schema, step.columns, "select")
            expressions = [
                f"{quote_identifier(column)}"
                + (f" AS {quote_identifier(step.rename[column])}" if column in step.rename else "")
                for column in step.columns
            ]
            ctes.append(
                (
                    name,
                    f"SELECT {', '.join(expressions)} FROM {quote_identifier(current_ref)}",
                )
            )
            current_ref = name
            schema = {step.rename.get(column, column): schema[column] for column in step.columns}
            joinable = False

    sql = _with_ctes(ctes, f"SELECT * FROM {quote_identifier(current_ref)}")
    _validate_generated_sql(sql, settings.analytics_sql_max_bytes)
    if plan.chart is not None:
        try:
            validate_chart(plan.chart, schema)
        except ValueError as exc:
            raise PlanValidationError(str(exc)) from exc
    return CompiledSQLPlan(
        sql=sql,
        parameters=parameters,
        schema=schema,
        source=source,
        relationship_ids=relationship_ids,
        views=views,
        joins=joins,
    )


def _register_views(connection: Any, views: Mapping[str, Path]) -> None:
    for name, path in views.items():
        try:
            connection.execute(
                f"CREATE OR REPLACE TEMP VIEW {quote_identifier(name)} AS "
                f"SELECT * FROM read_parquet({quote_string(str(path))})",
            )
        except Exception as exc:
            raise PlanDataError("Unable to create a read-only SQL view for stored data") from exc


def _normalise_sql_frame(
    frame: pd.DataFrame, schema: Mapping[str, ValueType] | None = None
) -> pd.DataFrame:
    for column in frame.columns:
        is_date = schema is not None and schema.get(column) is ValueType.DATE
        series = frame[column].map(_normalise_value)
        if is_date:
            series = series.map(
                lambda v: v[:10] if isinstance(v, str) and v.endswith("T00:00:00") else v
            )
        frame[column] = series
    return frame


def _parity_rows(left: list[dict[str, Any]], right: list[dict[str, Any]]) -> bool:
    return left == right


def execute_sql_with_parity(
    db: Session,
    *,
    workspace_id: UUID,
    plan: AnalyticsPlan,
    storage_root: Path,
    settings: Settings,
    pandas_result: AnalyticsResult,
) -> tuple[AnalyticsResult, str, bool]:
    """Execute generated SQL and compare its rows/columns exactly with Pandas."""
    started = datetime.now(pandas_result.started_at.tzinfo)
    timer_start = time.perf_counter()
    compiled = compile_sql_plan(db, workspace_id=workspace_id, plan=plan, settings=settings)
    connection = duckdb.connect(database=":memory:")
    try:
        _register_views(connection, compiled.views)
        try:
            frame = connection.execute(compiled.sql, compiled.parameters).fetchdf()
        except Exception as exc:
            raise PlanDataError("Read-only SQL execution failed") from exc
    finally:
        connection.close()
    if len(frame.index) > settings.analytics_max_result_rows:
        raise PlanLimitError(
            f"Analytics result exceeds {settings.analytics_max_result_rows:,} rows"
        )
    frame = _normalise_sql_frame(frame, schema=compiled.schema)
    rows = _records(frame)
    columns = _column_public(compiled.schema)
    pandas_columns = pandas_result.columns
    if columns != pandas_columns or not _parity_rows(rows, pandas_result.rows):
        raise PlanDataError("SQL/Pandas parity check failed: names, values or ordering differ")
    return (
        AnalyticsResult(
            result_id=uuid4(),
            engine="duckdb_sql",
            dataset=plan.dataset,
            source=plan.source,
            source_version=compiled.source.version.version,
            relationship_ids=compiled.relationship_ids,
            columns=columns,
            rows=rows,
            row_count=len(rows),
            join_stats=[],
            chart=plan.chart.model_dump(by_alias=True) if plan.chart else None,
            started_at=started,
            duration_ms=round((time.perf_counter() - timer_start) * 1000, 3),
        ),
        compiled.sql,
        True,
    )
