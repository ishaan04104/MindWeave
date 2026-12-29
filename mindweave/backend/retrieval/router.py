"""Retrieval advisor, local search and citation viewer endpoints."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status

from mindweave.analytics.errors import AnalyticsTargetNotFound, PlanLimitError, PlanValidationError
from mindweave.backend.auth.dependencies import AppSettings, DbSession
from mindweave.backend.retrieval.service import get_advice, search, view_citation
from mindweave.backend.schemas.retrieval import (
    CitationViewPublic,
    RetrievalAdvicePublic,
    RetrievalSearchRequest,
    RetrievalSearchResponse,
)
from mindweave.security.access import Permission, WorkspaceAccess, require_permission

router = APIRouter(prefix="/workspaces/{workspace_id}/retrieval", tags=["retrieval"])

CanReadRetrieval = Annotated[WorkspaceAccess, Depends(require_permission(Permission.DATASETS_READ))]


@router.get("/advice", response_model=RetrievalAdvicePublic)
def retrieval_advice(
    access: CanReadRetrieval,
    question: str = Query(min_length=1, max_length=10_000),
) -> RetrievalAdvicePublic:
    """Recommend retrieval or keep a numerical question on the analytics path."""
    del access
    return get_advice(question)


@router.post("/search", response_model=RetrievalSearchResponse)
def retrieval_search(
    request: RetrievalSearchRequest,
    access: CanReadRetrieval,
    db: DbSession,
    settings: AppSettings,
) -> RetrievalSearchResponse:
    """Search active workspace text locally and return opaque, versioned citations."""
    try:
        return search(
            db,
            workspace_id=access.workspace.id,
            query=request.query,
            strategy=request.strategy,
            top_k=request.top_k,
            storage_root=settings.storage_dir,
            settings=settings,
            dataset_name=request.dataset,
        )
    except PlanLimitError as exc:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail=str(exc)
        ) from exc
    except PlanValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc


@router.get("/citations/{citation_id}", response_model=CitationViewPublic)
def citation_view(
    citation_id: UUID,
    access: CanReadRetrieval,
    db: DbSession,
    settings: AppSettings,
) -> CitationViewPublic:
    """Resolve a citation only after rechecking workspace ownership and source coordinates."""
    try:
        return view_citation(
            db,
            workspace_id=access.workspace.id,
            citation_id=citation_id,
            storage_root=settings.storage_dir,
        )
    except AnalyticsTargetNotFound as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
