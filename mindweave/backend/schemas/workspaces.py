"""Request/response schemas for workspaces and membership."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, EmailStr, Field, field_validator

from mindweave.backend.models import WorkspaceRole
from mindweave.backend.schemas.common import StrictRequest

# The owner role belongs to the workspace creator and is never granted via the API.
AssignableRole = Literal["admin", "member", "viewer"]


class WorkspaceCreate(StrictRequest):
    name: str = Field(min_length=1, max_length=120)

    @field_validator("name")
    @classmethod
    def _clean_name(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            msg = "Workspace name must not be blank"
            raise ValueError(msg)
        return stripped


class WorkspaceUpdate(StrictRequest):
    name: str = Field(min_length=1, max_length=120)

    @field_validator("name")
    @classmethod
    def _clean_name(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            msg = "Workspace name must not be blank"
            raise ValueError(msg)
        return stripped


class WorkspacePublic(BaseModel):
    id: UUID
    name: str
    role: WorkspaceRole
    created_by_id: UUID | None
    created_at: datetime
    updated_at: datetime


class MemberAdd(StrictRequest):
    email: EmailStr
    role: AssignableRole = "member"


class MemberUpdate(StrictRequest):
    role: AssignableRole


class MemberPublic(BaseModel):
    user_id: UUID
    email: str
    full_name: str
    role: WorkspaceRole
    joined_at: datetime
