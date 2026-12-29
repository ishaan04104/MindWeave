"""Request/response schemas for dataset versions, profiles and review."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from mindweave.backend.models import DatasetStatus
from mindweave.backend.schemas.common import StrictRequest
from mindweave.ingestion.types import ColumnType, Sensitivity, SourceType, TableKind


class VersionReviewRequest(StrictRequest):
    """Admin review decision: allow or block external processing of this version."""

    external_processing_allowed: bool


class ColumnProfilePublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    name: str
    ordinal: int
    inferred_type: ColumnType
    nullable: bool
    null_count: int
    null_rate: float
    distinct_count: int
    is_candidate_key: bool
    role: str
    allowed_aggregations: list[str]
    stats: dict[str, Any]
    sensitivity: Sensitivity
    sensitivity_reason: str | None


class TableProfilePublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    kind: TableKind
    row_count: int
    column_count: int
    rejected_row_count: int
    warnings: list[str]
    columns: list[ColumnProfilePublic]


class VersionPublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    dataset_id: UUID
    version: int
    status: DatasetStatus
    source_type: SourceType
    source_filename: str
    media_type: str
    size_bytes: int
    fingerprint: str
    row_count: int | None
    table_count: int
    page_count: int | None
    rejected_row_count: int
    external_processing_allowed: bool
    error: str | None
    uploaded_by_id: UUID | None
    reviewed_by_id: UUID | None
    reviewed_at: datetime | None
    completed_at: datetime | None
    created_at: datetime


class VersionDetail(VersionPublic):
    tables: list[TableProfilePublic]
