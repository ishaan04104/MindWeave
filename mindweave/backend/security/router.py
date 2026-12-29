"""Security audit endpoint."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, StringConstraints

from mindweave.backend.auth.dependencies import DbSession
from mindweave.backend.schemas.security import SecurityEventPublic
from mindweave.backend.security.service import list_events, record_event
from mindweave.security.access import Permission, WorkspaceAccess, require_permission
from mindweave.security.guardrails import scan_text

router = APIRouter(prefix="/workspaces/{workspace_id}/security", tags=["security"])
CanReadAudit = Annotated[
    WorkspaceAccess, Depends(require_permission(Permission.SECURITY_AUDIT_READ))
]
CanScan = Annotated[WorkspaceAccess, Depends(require_permission(Permission.DATASETS_READ))]


class SecurityScanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: Annotated[str, StringConstraints(min_length=1, max_length=20_000)]


@router.post("/scan")
def scan_payload(
    request: SecurityScanRequest,
    access: CanScan,
    db: DbSession,
) -> dict[str, object]:
    """Scan any prompt, response, or chunk for prompt injection and data leakage."""
    report = scan_text(request.text)
    if not report.safe:
        record_event(
            db,
            workspace_id=access.workspace.id,
            user_id=access.user.id,
            event_type="security.guardrail_scan",
            outcome="blocked" if report.severity == "high" else "flagged",
            metadata={"severity": report.severity, "findings": report.findings},
        )
    return {
        "safe": report.safe,
        "severity": report.severity,
        "prompt_injection": report.prompt_injection,
        "data_leakage": report.data_leakage,
        "findings": report.findings,
        "sanitized_text": report.sanitized_text,
    }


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
