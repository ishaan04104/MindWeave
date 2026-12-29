"""API schemas for sanitised security audit events."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class SecurityEventPublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    workspace_id: UUID
    user_id: UUID | None
    event_type: str
    outcome: str
    event_metadata: dict[str, Any] = Field(
        validation_alias="event_metadata", serialization_alias="metadata"
    )
    created_at: datetime
