"""Resumable thread and result-reference endpoints."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status

from mindweave.backend.auth.dependencies import DbSession
from mindweave.backend.memory.service import (
    ThreadNotFoundError,
    add_message,
    add_result_reference,
    create_thread,
    get_result_reference,
    get_thread,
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

router = APIRouter(prefix="/workspaces/{workspace_id}/threads", tags=["memory"])
CanReadThreads = Annotated[WorkspaceAccess, Depends(require_permission(Permission.DATASETS_READ))]


@router.post("", response_model=ThreadPublic, status_code=status.HTTP_201_CREATED)
def create(
    workspace_id: UUID,
    request: ThreadCreate,
    access: CanReadThreads,
    db: DbSession,
) -> ThreadPublic:
    return ThreadPublic.model_validate(
        create_thread(db, workspace_id=access.workspace.id, user_id=access.user.id, request=request)
    )


@router.get("", response_model=list[ThreadPublic])
def list_all(workspace_id: UUID, access: CanReadThreads, db: DbSession) -> list[ThreadPublic]:
    return [
        ThreadPublic.model_validate(thread)
        for thread in list_threads(db, workspace_id=access.workspace.id, user_id=access.user.id)
    ]


@router.get("/{thread_id}", response_model=ThreadDetail)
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


@router.post(
    "/{thread_id}/messages", response_model=MessagePublic, status_code=status.HTTP_201_CREATED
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
    "/{thread_id}/results",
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


@router.get("/results/{result_id}", response_model=ResultReferencePublic)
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
