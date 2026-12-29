"""Request/response schemas for the dataset registry."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from mindweave.backend.models import DatasetStatus
from mindweave.backend.schemas.common import StrictRequest


def _clean_dataset_name(value: str) -> str:
    stripped = value.strip()
    if not stripped:
        msg = "Dataset name must not be blank"
        raise ValueError(msg)
    return stripped


def _clean_description(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


class DatasetCreate(StrictRequest):
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)

    @field_validator("name")
    @classmethod
    def _clean_name(cls, value: str) -> str:
        return _clean_dataset_name(value)

    @field_validator("description")
    @classmethod
    def _clean_desc(cls, value: str | None) -> str | None:
        return _clean_description(value)


class DatasetUpdate(StrictRequest):
    """Partial update: only fields present in the request body are applied.

    Sending ``"description": null`` clears the description. ``name`` may not be
    null when present.
    """

    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)

    @field_validator("name")
    @classmethod
    def _clean_name(cls, value: str | None) -> str:
        if value is None:
            msg = "Dataset name cannot be null"
            raise ValueError(msg)
        return _clean_dataset_name(value)

    @field_validator("description")
    @classmethod
    def _clean_desc(cls, value: str | None) -> str | None:
        return _clean_description(value)


class DatasetPublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    workspace_id: UUID
    name: str
    description: str | None
    status: DatasetStatus
    version: int
    created_by_id: UUID | None
    created_at: datetime
    updated_at: datetime
