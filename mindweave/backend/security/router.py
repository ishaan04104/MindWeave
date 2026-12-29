"""Security audit endpoint."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from mindweave.backend.auth.dependencies import DbSession
from mindweave.backend.schemas.security import SecurityEventPublic
from mindweave.backend.security.service import list_events
from mindweave.security.access import Permission, WorkspaceAccess, require_permission

router = APIRouter(prefix="/workspaces/{workspace_id}/security", tags=["security"])
CanReadAudit = Annotated[
    WorkspaceAccess, Depends(require_permission(Permission.SECURITY_AUDIT_READ))
]


@router.get("/events", response_model=list[SecurityEventPublic])
def security_events(
    workspace_id: UUID,
    access: CanReadAudit,
    db: DbSession,
    limit: int = Query(default=100, ge=1, le=500),
) -> list[SecurityEventPublic]:
    del workspace_id
    return [
        SecurityEventPublic.model_validate(event)
        for event in list_events(db, access.workspace.id, limit)
    ]
