"""Analytics execution endpoint."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status

from mindweave.analytics.errors import (
    AnalyticsTargetNotFound,
    PlanDataError,
    PlanLimitError,
    PlanValidationError,
)
from mindweave.analytics.plan import AnalyticsPlan
from mindweave.backend.analytics.service import execute_plan
from mindweave.backend.analytics.sql import execute_sql_with_parity
from mindweave.backend.auth.dependencies import AppSettings, DbSession
from mindweave.backend.schemas.analytics import AnalyticsParity, AnalyticsResult, SQLAnalyticsResult
from mindweave.security.access import Permission, WorkspaceAccess, require_permission

router = APIRouter(prefix="/workspaces/{workspace_id}/analytics", tags=["analytics"])

CanExecuteAnalytics = Annotated[
    WorkspaceAccess, Depends(require_permission(Permission.DATASETS_READ))
]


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
