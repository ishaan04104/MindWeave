"""API schemas for resumable threads and invalidatable result references."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from mindweave.backend.models import ResultReferenceStatus, ThreadMessageRole


class ThreadCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Annotated[str, StringConstraints(min_length=1, max_length=200)]


class MessageCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant", "system", "tool"]
    content: Annotated[str, StringConstraints(min_length=1, max_length=50_000)]


class SourceVersionRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset_id: UUID
    version: int = Field(ge=1)


class ResultReferenceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Annotated[str, StringConstraints(min_length=1, max_length=40)]
    source_versions: list[SourceVersionRef] = Field(default_factory=list, max_length=50)
    payload: dict[str, Any] = Field(default_factory=dict)


class MessagePublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    role: ThreadMessageRole
    content: str
    created_at: datetime


class ResultReferencePublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    kind: str
    source_versions: list[dict[str, Any]]
    payload: dict[str, Any]
    status: ResultReferenceStatus
    invalidation_reason: str | None
    created_at: datetime
    invalidated_at: datetime | None


class ThreadPublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    workspace_id: UUID
    owner_user_id: UUID
    title: str
    created_at: datetime
    updated_at: datetime


class ThreadDetail(ThreadPublic):
    messages: list[MessagePublic]
    results: list[ResultReferencePublic]
