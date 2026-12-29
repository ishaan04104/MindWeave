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
from mindweave.backend.auth.dependencies import AppSettings, DbSession
from mindweave.backend.schemas.analytics import AnalyticsResult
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
