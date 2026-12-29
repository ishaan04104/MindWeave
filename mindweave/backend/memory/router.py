"""Resumable thread and result-reference endpoints."""

from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, ConfigDict, StringConstraints

from mindweave.backend.auth.dependencies import AppSettings, DbSession
from mindweave.backend.memory.service import (
    ThreadNotFoundError,
    add_memory_fact,
    add_message,
    add_result_reference,
    create_thread,
    delete_memory_fact,
    get_result_reference,
    get_thread,
    list_memory_facts,
    list_threads,
)
from mindweave.backend.schemas.memory import (
    MessageCreate,
    MessagePublic,
    ResultReferenceCreate,
    ResultReferencePublic,
    ThreadCreate,
    ThreadDetail,
    ThreadPublic,
)
from mindweave.security.access import Permission, WorkspaceAccess, require_permission
from mindweave.services.cache import cache_stats, invalidate_workspace_cache

router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["memory"])
CanReadThreads = Annotated[WorkspaceAccess, Depends(require_permission(Permission.DATASETS_READ))]
CanManageCache = Annotated[
    WorkspaceAccess, Depends(require_permission(Permission.SECURITY_AUDIT_READ))
]


@router.get("/memory/cache-stats")
def get_cache_stats(access: CanReadThreads, settings: AppSettings) -> dict[str, Any]:
    """Return Redis / in-memory prompt & retrieval cache hit/miss metrics."""
    del access
    return cache_stats(redis_url=settings.redis_url)


@router.post("/memory/cache-clear")
def clear_cache(access: CanManageCache, settings: AppSettings) -> dict[str, int]:
    """Invalidate every cached prompt, retrieval and analytics entry for this workspace."""
    removed = invalidate_workspace_cache(access.workspace.id, redis_url=settings.redis_url)
    return {"removed_keys": removed}


class MemoryFactCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: Annotated[str, StringConstraints(min_length=3, max_length=500)]
    category: Annotated[str, StringConstraints(min_length=2, max_length=30)] = "preference"


@router.get("/memory/facts")
def get_facts(access: CanReadThreads, db: DbSession) -> list[dict[str, Any]]:
    """List durable facts/preferences selectively saved for this user."""
    facts = list_memory_facts(db, workspace_id=access.workspace.id, user_id=access.user.id)
    return [
        {
            "id": str(f.id),
            "category": f.category,
            "content": f.content,
            "created_at": f.created_at.isoformat(),
        }
        for f in facts
    ]


@router.post("/memory/facts", status_code=status.HTTP_201_CREATED)
def create_fact(payload: MemoryFactCreate, access: CanReadThreads, db: DbSession) -> dict[str, Any]:
    fact = add_memory_fact(
        db,
        workspace_id=access.workspace.id,
        user_id=access.user.id,
        content=payload.content,
        category=payload.category,
    )
    if fact is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Fact blocked by safety guardrails (contains secret/PII or injection).",
        )
    return {
        "id": str(fact.id),
        "category": fact.category,
        "content": fact.content,
        "created_at": fact.created_at.isoformat(),
    }


@router.delete("/memory/facts/{fact_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_fact(fact_id: UUID, access: CanReadThreads, db: DbSession) -> Response:
    if not delete_memory_fact(
        db, workspace_id=access.workspace.id, user_id=access.user.id, fact_id=fact_id
    ):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Memory fact not found")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/threads", response_model=ThreadPublic, status_code=status.HTTP_201_CREATED)
def create(
    workspace_id: UUID,
    request: ThreadCreate,
    access: CanReadThreads,
    db: DbSession,
) -> ThreadPublic:
    return ThreadPublic.model_validate(
        create_thread(db, workspace_id=access.workspace.id, user_id=access.user.id, request=request)
    )


@router.get("/threads", response_model=list[ThreadPublic])
def list_all(workspace_id: UUID, access: CanReadThreads, db: DbSession) -> list[ThreadPublic]:
    return [
        ThreadPublic.model_validate(thread)
        for thread in list_threads(db, workspace_id=access.workspace.id, user_id=access.user.id)
    ]


@router.get("/threads/{thread_id}", response_model=ThreadDetail)
def read(
    workspace_id: UUID, thread_id: UUID, access: CanReadThreads, db: DbSession
) -> ThreadDetail:
    try:
        return ThreadDetail.model_validate(
            get_thread(
                db,
                workspace_id=access.workspace.id,
                user_id=access.user.id,
                thread_id=thread_id,
            )
        )
    except ThreadNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.delete("/threads/{thread_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_thread(
    workspace_id: UUID, thread_id: UUID, access: CanReadThreads, db: DbSession
) -> Response:
    del workspace_id
    try:
        thread = get_thread(
            db,
            workspace_id=access.workspace.id,
            user_id=access.user.id,
            thread_id=thread_id,
        )
    except ThreadNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    db.delete(thread)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/threads/{thread_id}/messages",
    response_model=MessagePublic,
    status_code=status.HTTP_201_CREATED,
)
def message(
    workspace_id: UUID,
    thread_id: UUID,
    request: MessageCreate,
    access: CanReadThreads,
    db: DbSession,
) -> MessagePublic:
    try:
        return MessagePublic.model_validate(
            add_message(
                db,
                workspace_id=access.workspace.id,
                user_id=access.user.id,
                thread_id=thread_id,
                request=request,
            )
        )
    except ThreadNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post(
    "/threads/{thread_id}/results",
    response_model=ResultReferencePublic,
    status_code=status.HTTP_201_CREATED,
)
def result(
    workspace_id: UUID,
    thread_id: UUID,
    request: ResultReferenceCreate,
    access: CanReadThreads,
    db: DbSession,
) -> ResultReferencePublic:
    try:
        return ResultReferencePublic.model_validate(
            add_result_reference(
                db,
                workspace_id=access.workspace.id,
                user_id=access.user.id,
                thread_id=thread_id,
                request=request,
            )
        )
    except ThreadNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/threads/results/{result_id}", response_model=ResultReferencePublic)
def read_result(
    workspace_id: UUID,
    result_id: UUID,
    access: CanReadThreads,
    db: DbSession,
) -> ResultReferencePublic:
    try:
        return ResultReferencePublic.model_validate(
            get_result_reference(
                db,
                workspace_id=access.workspace.id,
                user_id=access.user.id,
                result_id=result_id,
            )
        )
    except ThreadNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
