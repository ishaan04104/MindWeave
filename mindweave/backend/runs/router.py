"""Unified workspace activity timeline (workflow runs, indexes, evals, results, events)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select

from mindweave.backend.auth.dependencies import DbSession
from mindweave.backend.models import (
    ConversationThread,
    EvaluationRun,
    RagIndex,
    ResultReference,
    WorkflowRun,
)
from mindweave.backend.security.service import list_events
from mindweave.security.access import Permission, WorkspaceAccess, require_permission

router = APIRouter(prefix="/workspaces/{workspace_id}/runs", tags=["runs"])
CanReadRuns = Annotated[WorkspaceAccess, Depends(require_permission(Permission.DATASETS_READ))]


@router.get("")
def list_runs(
    access: CanReadRuns,
    db: DbSession,
    limit: int = Query(default=25, ge=1, le=100),
) -> dict[str, Any]:
    """Return a consolidated view of recent workspace execution artifacts."""
    ws_id = access.workspace.id
    user_id = access.user.id

    workflow_runs = list(
        db.scalars(
            select(WorkflowRun)
            .where(WorkflowRun.workspace_id == ws_id)
            .order_by(WorkflowRun.created_at.desc())
            .limit(limit)
        )
    )
    rag_indexes = list(
        db.scalars(
            select(RagIndex)
            .where(RagIndex.workspace_id == ws_id)
            .order_by(RagIndex.created_at.desc())
            .limit(limit)
        )
    )
    evaluations = list(
        db.scalars(
            select(EvaluationRun)
            .where(EvaluationRun.workspace_id == ws_id)
            .order_by(EvaluationRun.created_at.desc())
            .limit(limit)
        )
    )
    results = list(
        db.scalars(
            select(ResultReference)
            .join(ConversationThread, ResultReference.thread_id == ConversationThread.id)
            .where(
                ResultReference.workspace_id == ws_id,
                ConversationThread.owner_user_id == user_id,
            )
            .order_by(ResultReference.created_at.desc())
            .limit(limit)
        )
    )
    security_events: list[dict[str, Any]] = []
    if access.has(Permission.SECURITY_AUDIT_READ):
        security_events = [
            {
                "id": str(ev.id),
                "event_type": ev.event_type,
                "outcome": ev.outcome,
                "metadata": ev.event_metadata,
                "created_at": ev.created_at.isoformat(),
            }
            for ev in list_events(db, ws_id, limit)
        ]

    return {
        "workflow_runs": [
            {
                "id": str(r.id),
                "workflow_id": str(r.workflow_id),
                "status": r.status,
                "duration_ms": r.duration_ms,
                "error": r.error,
                "created_at": r.created_at.isoformat(),
            }
            for r in workflow_runs
        ],
        "rag_indexes": [
            {
                "id": str(i.id),
                "status": i.status,
                "embedding_provider": i.embedding_provider,
                "embedding_model": i.embedding_model,
                "chunking_strategy": i.chunking_strategy,
                "chunk_count": i.chunk_count,
                "duration_ms": i.duration_ms,
                "created_at": i.created_at.isoformat(),
            }
            for i in rag_indexes
        ],
        "evaluations": [
            {
                "id": str(e.id),
                "name": e.name,
                "top_k": e.top_k,
                "case_count": e.case_count,
                "created_at": e.created_at.isoformat(),
            }
            for e in evaluations
        ],
        "saved_results": [
            {
                "id": str(res.id),
                "kind": res.kind,
                "status": res.status.value,
                "invalidation_reason": res.invalidation_reason,
                "created_at": res.created_at.isoformat(),
            }
            for res in results
        ],
        "security_events": security_events,
    }
