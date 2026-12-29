"""Analytics execution endpoint."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import joinedload, selectinload

from mindweave.analytics.errors import (
    AnalyticsTargetNotFound,
    PlanDataError,
    PlanLimitError,
    PlanValidationError,
)
from mindweave.analytics.plan import AnalyticsPlan
from mindweave.backend.analytics.service import _active_tables, execute_plan
from mindweave.backend.analytics.sql import execute_sql_with_parity
from mindweave.backend.auth.dependencies import AppSettings, DbSession
from mindweave.backend.models import DatasetTable, DatasetVersion, TableRelationship
from mindweave.backend.schemas.analytics import AnalyticsParity, AnalyticsResult, SQLAnalyticsResult
from mindweave.ingestion.relationships import RelationshipStatus
from mindweave.security.access import Permission, WorkspaceAccess, require_permission

router = APIRouter(prefix="/workspaces/{workspace_id}/analytics", tags=["analytics"])

CanExecuteAnalytics = Annotated[
    WorkspaceAccess, Depends(require_permission(Permission.DATASETS_READ))
]


@router.get("/sources")
def list_analytics_sources(
    access: CanExecuteAnalytics,
    db: DbSession,
) -> dict[str, object]:
    """List active structured tables, columns and approved relationships for plan authoring."""
    tables = list(
        db.scalars(
            select(DatasetTable)
            .join(DatasetVersion, DatasetTable.version_id == DatasetVersion.id)
            .where(DatasetTable.id.in_([t.id for t in _active_tables(db, access.workspace.id)]))
            .options(
                joinedload(DatasetTable.version).joinedload(DatasetVersion.dataset),
                selectinload(DatasetTable.columns),
            )
            .order_by(DatasetTable.name)
        )
    )
    data_tables = [t for t in tables if t.kind.value == "data"]
    approved = list(
        db.scalars(
            select(TableRelationship).where(
                TableRelationship.workspace_id == access.workspace.id,
                TableRelationship.status == RelationshipStatus.APPROVED,
            )
        )
    )
    table_lookup = {str(t.id): t for t in data_tables}
    return {
        "tables": [
            {
                "table_id": str(table.id),
                "dataset": table.version.dataset.name,
                "source": table.name,
                "version": table.version.version,
                "row_count": table.row_count,
                "columns": [
                    {
                        "name": col.name,
                        "type": col.inferred_type.value,
                        "role": col.role,
                        "allowed_aggregations": list(col.allowed_aggregations),
                        "sensitivity": col.sensitivity.value,
                    }
                    for col in table.columns
                ],
            }
            for table in data_tables
        ],
        "approved_relationships": [
            {
                "id": str(rel.id),
                "from_table": table_lookup[str(rel.from_table_id)].name
                if str(rel.from_table_id) in table_lookup
                else str(rel.from_table_id),
                "from_columns": list(rel.from_columns),
                "to_table": table_lookup[str(rel.to_table_id)].name
                if str(rel.to_table_id) in table_lookup
                else str(rel.to_table_id),
                "to_columns": list(rel.to_columns),
                "cardinality": rel.cardinality.value,
                "join_type": rel.join_type.value,
            }
            for rel in approved
        ],
    }


@router.get("/templates")
def list_analytics_templates(
    access: CanExecuteAnalytics,
    db: DbSession,
) -> list[dict[str, object]]:
    """Return ready-to-run starter JSON plans generated from active workspace tables."""
    sources = list_analytics_sources(access=access, db=db)
    tables: list[dict[str, object]] = sources["tables"]  # type: ignore[assignment]
    templates: list[dict[str, object]] = []
    for table in tables[:6]:
        cols: list[dict[str, object]] = table["columns"]  # type: ignore[assignment]
        select_cols = [str(c["name"]) for c in cols[:5]]
        if not select_cols:
            continue
        templates.append(
            {
                "label": f"Preview {table['dataset']} · {table['source']}",
                "plan": {
                    "engine": "pandas",
                    "dataset": table["dataset"],
                    "source": table["source"],
                    "steps": [
                        {"op": "select", "columns": select_cols},
                        {"op": "limit", "rows": 20},
                    ],
                },
            }
        )
        measure = next(
            (c for c in cols if c["type"] in {"integer", "decimal"} and c["role"] == "measure"),
            None,
        )
        dim = next(
            (c for c in cols if c["type"] == "string" and c["sensitivity"] == "none"),
            None,
        )
        if measure and dim:
            templates.append(
                {
                    "label": f"{measure['name']} by {dim['name']} ({table['source']})",
                    "plan": {
                        "engine": "pandas",
                        "dataset": table["dataset"],
                        "source": table["source"],
                        "steps": [
                            {
                                "op": "group_by",
                                "keys": [dim["name"]],
                                "metrics": [
                                    {
                                        "fn": "sum",
                                        "col": measure["name"],
                                        "as": f"total_{measure['name']}",
                                    },
                                    {
                                        "fn": "mean",
                                        "col": measure["name"],
                                        "as": f"avg_{measure['name']}",
                                    },
                                ],
                            },
                            {
                                "op": "sort",
                                "by": [f"total_{measure['name']}"],
                                "ascending": [False],
                            },
                            {"op": "limit", "rows": 10},
                        ],
                        "chart": {
                            "type": "bar",
                            "x": str(dim["name"]),
                            "y": f"total_{measure['name']}",
                        },
                    },
                }
            )
    return templates


@router.post("/execute", response_model=AnalyticsResult)
def execute_analytics(
    workspace_id: UUID,
    plan: AnalyticsPlan,
    access: CanExecuteAnalytics,
    db: DbSession,
    settings: AppSettings,
) -> AnalyticsResult:
    """Execute a strict, allowlisted Pandas plan against the active workspace schema."""
    try:
        return execute_plan(
            db,
            workspace_id=access.workspace.id,
            plan=plan,
            storage_root=settings.storage_dir,
            settings=settings,
        )
    except AnalyticsTargetNotFound as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except PlanDataError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except PlanLimitError as exc:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail=str(exc)
        ) from exc
    except PlanValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc


@router.post("/execute-sql", response_model=SQLAnalyticsResult)
def execute_sql(
    workspace_id: UUID,
    plan: AnalyticsPlan,
    access: CanExecuteAnalytics,
    db: DbSession,
    settings: AppSettings,
) -> SQLAnalyticsResult:
    """Execute the plan as read-only DuckDB SQL and prove exact Pandas parity."""
    try:
        pandas_result = execute_plan(
            db,
            workspace_id=access.workspace.id,
            plan=plan,
            storage_root=settings.storage_dir,
            settings=settings,
        )
        sql_result, sql, matches = execute_sql_with_parity(
            db,
            workspace_id=access.workspace.id,
            plan=plan,
            storage_root=settings.storage_dir,
            settings=settings,
            pandas_result=pandas_result,
        )
        return SQLAnalyticsResult(
            **sql_result.model_dump(),
            sql=sql,
            parity=AnalyticsParity(
                checked=True,
                matches=matches,
                pandas_result_id=pandas_result.result_id,
                compared_rows=sql_result.row_count,
                compared_columns=len(sql_result.columns),
            ),
        )
    except AnalyticsTargetNotFound as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except PlanDataError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except PlanLimitError as exc:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail=str(exc)
        ) from exc
    except PlanValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
