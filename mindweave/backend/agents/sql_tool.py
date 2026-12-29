"""Deterministic natural-language to validated Analytics/SQL executor for bots.

Never executes model-generated SQL or Python. Inspects authorised active tables,
selects the best matching table/metric/dimension, constructs a strict Pydantic
``AnalyticsPlan``, and runs it through BOTH Pandas and read-only DuckDB SQL
with exact parity proof.
"""

from __future__ import annotations

import re
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload

from mindweave.analytics.plan import AnalyticsPlan
from mindweave.backend.analytics.service import _active_tables, execute_plan
from mindweave.backend.analytics.sql import execute_sql_with_parity
from mindweave.backend.config import Settings
from mindweave.backend.models import DatasetTable, DatasetVersion
from mindweave.ingestion.types import ColumnType, Sensitivity, TableKind

_WORD_RE = re.compile(r"[a-z0-9_]+")

_AGG_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("mean", ("average", "avg", "mean")),
    ("sum", ("total", "sum", "spend", "spent", "revenue", "cost", "budget", "payroll")),
    ("max", ("highest", "max", "maximum", "largest", "top", "most")),
    ("min", ("lowest", "min", "minimum", "smallest", "least")),
    ("count", ("count", "how many", "number of")),
)


def _tokens(text: str) -> set[str]:
    return {tok for tok in _WORD_RE.findall(text.casefold()) if len(tok) > 1}


def _score_table(question_tokens: set[str], table: DatasetTable) -> int:
    score = 0
    ds_tokens = _tokens(table.version.dataset.name)
    tbl_tokens = _tokens(table.name)
    col_tokens: set[str] = set()
    for col in table.columns:
        col_tokens.update(_tokens(col.name))
    score += len(question_tokens & tbl_tokens) * 6
    score += len(question_tokens & ds_tokens) * 3
    score += len(question_tokens & col_tokens) * 4
    # Helpful domain aliases.
    tbl_lower = table.name.casefold()
    if (
        {"salary", "salaries", "pay", "headcount", "employee", "employees"} & question_tokens
        and "employee" in tbl_lower
    ):
        score += 12
    if {"spend", "spent", "vendor", "cost", "expense"} & question_tokens and "spend" in tbl_lower:
        score += 12
    if {"budget", "forecast", "planned"} & question_tokens and "budget" in tbl_lower:
        score += 12
    if (
        {"ticket", "tickets", "incident", "inc", "e402"} & question_tokens
        and "ticket" in tbl_lower
    ):
        score += 10
    if {"order", "orders", "sales", "revenue"} & question_tokens and "order" in tbl_lower:
        score += 10
    return score


def _pick_aggregation(question_lower: str) -> str:
    for fn, keywords in _AGG_KEYWORDS:
        if any(kw in question_lower for kw in keywords):
            return fn
    return "sum"


def _is_analytics_question(question: str) -> bool:
    q = question.casefold()
    triggers = (
        "total",
        "sum",
        "average",
        "avg",
        "mean",
        "count",
        "how many",
        "highest",
        "lowest",
        "top",
        "spend",
        "salary",
        "salaries",
        "budget",
        "revenue",
        "orders",
        "employees",
        "departments",
        "timesheets",
        "table",
        "sql",
        "list ",
        "show ",
        "breakdown",
        "by department",
        "by vendor",
        "by month",
        "by priority",
        "by region",
        "by status",
    )
    return any(trig in q for trig in triggers)


def run_nl_analytics_query(
    db: Session,
    *,
    workspace_id: UUID,
    question: str,
    settings: Settings,
    selected_datasets: list[str] | None = None,
    force: bool = False,
) -> dict[str, Any] | None:
    """Build and execute a validated Pandas + DuckDB SQL parity query from natural language."""
    if not force and not _is_analytics_question(question):
        return None

    active_ids = [t.id for t in _active_tables(db, workspace_id)]
    if not active_ids:
        return None

    tables = list(
        db.scalars(
            select(DatasetTable)
            .join(DatasetVersion, DatasetTable.version_id == DatasetVersion.id)
            .where(DatasetTable.id.in_(active_ids))
            .options(
                joinedload(DatasetTable.version).joinedload(DatasetVersion.dataset),
                selectinload(DatasetTable.columns),
            )
            .order_by(DatasetTable.name)
        )
    )
    data_tables = [t for t in tables if t.kind is TableKind.DATA]
    if selected_datasets:
        allowed = {name.casefold() for name in selected_datasets}
        scoped = [t for t in data_tables if t.version.dataset.name.casefold() in allowed]
        if scoped:
            data_tables = scoped
    if not data_tables:
        return None

    q_lower = question.casefold()
    q_tokens = _tokens(question)
    scored = sorted(
        ((_score_table(q_tokens, table), table) for table in data_tables),
        key=lambda item: (-item[0], item[1].name),
    )
    table = scored[0][1]

    safe_cols = [col for col in table.columns if col.sensitivity is not Sensitivity.SENSITIVE]
    numeric_cols = [
        col
        for col in safe_cols
        if col.inferred_type in {ColumnType.INTEGER, ColumnType.DECIMAL} and col.role != "key"
    ]
    dim_cols = [
        col for col in safe_cols if col.inferred_type is ColumnType.STRING and col.role != "key"
    ]
    # Also allow explicit department_id / vendor_id / customer_id as group keys if named.
    id_dim_cols = [
        col
        for col in safe_cols
        if col.name.endswith("_id") and any(t in col.name.casefold() for t in q_tokens)
    ]

    # Pick explicit metric mentioned in question, else first measure.
    chosen_metric = next(
        (col for col in numeric_cols if _tokens(col.name) & q_tokens),
        numeric_cols[0] if numeric_cols else None,
    )
    chosen_dim = next(
        (col for col in [*id_dim_cols, *dim_cols] if _tokens(col.name) & q_tokens),
        None,
    )
    if chosen_dim is None and " by " in q_lower:
        after_by = q_lower.split(" by ", 1)[1]
        after_tokens = _tokens(after_by)
        chosen_dim = next(
            (col for col in [*dim_cols, *id_dim_cols] if _tokens(col.name) & after_tokens),
            dim_cols[0] if dim_cols else None,
        )

    agg_fn = _pick_aggregation(q_lower)
    want_grouped = (
        chosen_dim is not None
        and chosen_metric is not None
        and any(
            kw in q_lower
            for kw in (
                " by ",
                "total",
                "sum",
                "average",
                "avg",
                "mean",
                "highest",
                "lowest",
                "count",
            )
        )
    )
    if want_grouped and chosen_dim is not None and chosen_metric is not None:
        metric_alias = f"{agg_fn}_{chosen_metric.name}"
        count_col = safe_cols[0].name
        metrics: list[dict[str, Any]] = [
            {"fn": agg_fn, "col": chosen_metric.name, "as": metric_alias}
        ]
        if agg_fn != "count" and count_col != chosen_dim.name:
            metrics.append({"fn": "count", "col": count_col, "as": "row_count"})
        plan_dict: dict[str, Any] = {
            "engine": "pandas",
            "dataset": table.version.dataset.name,
            "source": table.name,
            "steps": [
                {"op": "group_by", "keys": [chosen_dim.name], "metrics": metrics},
                {
                    "op": "sort",
                    "by": [metric_alias],
                    "ascending": [agg_fn == "min"],
                },
                {"op": "limit", "rows": 15},
            ],
        }
    else:
        preview_cols = [col.name for col in safe_cols[:8]]
        if not preview_cols:
            return None
        sort_step: list[dict[str, Any]] = []
        if chosen_metric is not None and any(
            kw in q_lower for kw in ("highest", "top", "largest", "lowest")
        ):
            sort_step.append(
                {
                    "op": "sort",
                    "by": [chosen_metric.name],
                    "ascending": ["lowest" in q_lower],
                }
            )
        plan_dict = {
            "engine": "pandas",
            "dataset": table.version.dataset.name,
            "source": table.name,
            "steps": [
                {"op": "select", "columns": preview_cols},
                *sort_step,
                {"op": "limit", "rows": 15},
            ],
        }

    plan = AnalyticsPlan.model_validate(plan_dict)
    pd_res = execute_plan(
        db,
        workspace_id=workspace_id,
        plan=plan,
        storage_root=settings.storage_dir,
        settings=settings,
    )
    sql_res, sql, matches = execute_sql_with_parity(
        db,
        workspace_id=workspace_id,
        plan=plan,
        storage_root=settings.storage_dir,
        settings=settings,
        pandas_result=pd_res,
    )
    return {
        "dataset": table.version.dataset.name,
        "source": table.name,
        "source_version": table.version.version,
        "sql": sql,
        "columns": [c["name"] for c in sql_res.columns],
        "rows": sql_res.rows,
        "row_count": sql_res.row_count,
        "parity_matches": matches,
        "duration_ms": sql_res.duration_ms,
        "plan": plan_dict,
    }
