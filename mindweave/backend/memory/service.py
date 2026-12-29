"""Workspace/user-scoped thread memory and stale-result invalidation."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from mindweave.backend.models import (
    ConversationMessage,
    ConversationThread,
    ResultReference,
    ResultReferenceStatus,
    ThreadMessageRole,
)
from mindweave.backend.schemas.memory import (
    MessageCreate,
    ResultReferenceCreate,
    ThreadCreate,
)


class ThreadNotFoundError(Exception):
    """The thread or result is outside the authorised workspace/user scope."""


def _thread(db: Session, workspace_id: UUID, user_id: UUID, thread_id: UUID) -> ConversationThread:
    thread = db.scalar(
        select(ConversationThread)
        .where(
            ConversationThread.id == thread_id,
            ConversationThread.workspace_id == workspace_id,
            ConversationThread.owner_user_id == user_id,
        )
        .options(
            selectinload(ConversationThread.messages),
            selectinload(ConversationThread.results),
        )
    )
    if thread is None:
        raise ThreadNotFoundError("Thread not found")
    return thread


def create_thread(
    db: Session, *, workspace_id: UUID, user_id: UUID, request: ThreadCreate
) -> ConversationThread:
    thread = ConversationThread(
        workspace_id=workspace_id,
        owner_user_id=user_id,
        title=request.title.strip(),
    )
    db.add(thread)
    db.commit()
    db.refresh(thread)
    return thread


def list_threads(db: Session, *, workspace_id: UUID, user_id: UUID) -> list[ConversationThread]:
    return list(
        db.scalars(
            select(ConversationThread)
            .where(
                ConversationThread.workspace_id == workspace_id,
                ConversationThread.owner_user_id == user_id,
            )
            .order_by(ConversationThread.updated_at.desc(), ConversationThread.id)
        )
    )


def get_thread(
    db: Session, *, workspace_id: UUID, user_id: UUID, thread_id: UUID
) -> ConversationThread:
    return _thread(db, workspace_id, user_id, thread_id)


def add_message(
    db: Session,
    *,
    workspace_id: UUID,
    user_id: UUID,
    thread_id: UUID,
    request: MessageCreate,
) -> ConversationMessage:
    thread = _thread(db, workspace_id, user_id, thread_id)
    message = ConversationMessage(
        thread_id=thread.id,
        role=ThreadMessageRole(request.role),
        content=request.content,
    )
    thread.updated_at = datetime.now(UTC)
    db.add(message)
    db.commit()
    db.refresh(message)
    return message


def add_result_reference(
    db: Session,
    *,
    workspace_id: UUID,
    user_id: UUID,
    thread_id: UUID,
    request: ResultReferenceCreate,
) -> ResultReference:
    thread = _thread(db, workspace_id, user_id, thread_id)
    result = ResultReference(
        workspace_id=workspace_id,
        thread_id=thread.id,
        created_by_id=user_id,
        kind=request.kind,
        source_versions=[
            {"dataset_id": str(item.dataset_id), "version": item.version}
            for item in request.source_versions
        ],
        payload=request.payload,
    )
    thread.updated_at = datetime.now(UTC)
    db.add(result)
    db.commit()
    db.refresh(result)
    return result


def get_result_reference(
    db: Session, *, workspace_id: UUID, user_id: UUID, result_id: UUID
) -> ResultReference:
    result = db.scalar(
        select(ResultReference)
        .join(ConversationThread, ResultReference.thread_id == ConversationThread.id)
        .where(
            ResultReference.id == result_id,
            ResultReference.workspace_id == workspace_id,
            ConversationThread.owner_user_id == user_id,
        )
    )
    if result is None:
        raise ThreadNotFoundError("Result reference not found")
    return result


def invalidate_results_for_dataset(db: Session, dataset_id: UUID, new_version: int) -> int:
    """Invalidate old references when a dataset receives a new active version."""
    del new_version
    rows = db.scalars(
        select(ResultReference).where(ResultReference.status == ResultReferenceStatus.VALID)
    ).all()
    changed = 0
    dataset_text = str(dataset_id)
    for result in rows:
        if any(item.get("dataset_id") == dataset_text for item in result.source_versions):
            result.status = ResultReferenceStatus.INVALIDATED
            result.invalidation_reason = "A source dataset version changed"
            result.invalidated_at = datetime.now(UTC)
            changed += 1
    if changed:
        db.commit()
    return changed
