"""Sanitised security audit event persistence."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from mindweave.backend.models import SecurityEvent
from mindweave.security.redaction import redact_value


def record_event(
    db: Session,
    *,
    workspace_id: UUID,
    user_id: UUID | None,
    event_type: str,
    outcome: str,
    metadata: dict[str, Any] | None = None,
) -> SecurityEvent:
    event = SecurityEvent(
        workspace_id=workspace_id,
        user_id=user_id,
        event_type=event_type,
        outcome=outcome,
        event_metadata=redact_value(metadata or {}),
    )
    db.add(event)
    db.commit()
    db.refresh(event)
    return event


def list_events(db: Session, workspace_id: UUID, limit: int = 100) -> list[SecurityEvent]:
    return list(
        db.scalars(
            select(SecurityEvent)
            .where(SecurityEvent.workspace_id == workspace_id)
            .order_by(SecurityEvent.created_at.desc(), SecurityEvent.id)
            .limit(limit)
        )
    )
