"""Request/response schemas for schema keys, relationships, graph and join planning."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal, Self
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from mindweave.backend.schemas.common import StrictRequest
from mindweave.ingestion.relationships import (
    Cardinality,
    JoinType,
    PlanStatus,
    RelationshipStatus,
    ReviewDecision,
)
from mindweave.ingestion.types import ColumnType, Sensitivity, TableKind

ColumnName = Annotated[str, StringConstraints(min_length=1, max_length=200)]


class KeyCreate(StrictRequest):
    """Approve an ordered key tuple (single column or composite) on a table."""

    table_id: UUID
    columns: Annotated[list[ColumnName], Field(min_length=1, max_length=16)]

    @field_validator("columns")
    @classmethod
    def _unique_columns(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            msg = "Key columns must be unique"
            raise ValueError(msg)
        return value


class TableKeyPublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    workspace_id: UUID
    table_id: UUID
    columns: list[str]
    approved_by_id: UUID | None
    approved_at: datetime
    created_at: datetime


class RelationshipReviewRequest(StrictRequest):
    """Approve or reject a proposed join; approval revalidates uniqueness from data."""

    decision: ReviewDecision
    join_type: JoinType | None = None
    note: Annotated[str, StringConstraints(max_length=500)] | None = None

    @model_validator(mode="after")
    def _join_type_only_for_approval(self) -> Self:
        if self.decision is ReviewDecision.REJECT and self.join_type is not None:
            msg = "join_type can only be set when approving a relationship"
            raise ValueError(msg)
        return self


class RelationshipPublic(BaseModel):
    id: UUID
    workspace_id: UUID
    status: RelationshipStatus
    cardinality: Cardinality
    join_type: JoinType
    from_table_id: UUID
    from_dataset_id: UUID
    from_dataset_name: str
    from_table_name: str
    from_version: int
    from_columns: list[str]
    from_label: str
    to_table_id: UUID
    to_dataset_id: UUID
    to_dataset_name: str
    to_table_name: str
    to_version: int
    to_columns: list[str]
    to_label: str
    ambiguous: bool
    ambiguity_reason: str | None
    score: float
    evidence: dict[str, Any]
    decided_by_id: UUID | None
    decided_at: datetime | None
    decision_note: str | None
    created_at: datetime
    updated_at: datetime


class GraphColumnPublic(BaseModel):
    id: UUID
    name: str
    ordinal: int
    inferred_type: ColumnType
    nullable: bool
    role: str
    is_candidate_key: bool
    is_approved_key: bool
    sensitivity: Sensitivity
    sensitivity_reason: str | None


class GraphNodePublic(BaseModel):
    table_id: UUID
    dataset_id: UUID
    dataset_name: str
    version: int
    version_id: UUID
    table_name: str
    label: str
    kind: TableKind
    row_count: int
    column_count: int
    columns: list[GraphColumnPublic]
    # Single-column profile candidates that are not yet approved as keys.
    candidate_keys: list[list[str]]
    approved_keys: list[TableKeyPublic]


class SchemaGraphPublic(BaseModel):
    workspace_id: UUID
    node_count: int
    edge_count: int
    proposed_count: int
    approved_count: int
    rejected_count: int
    ambiguous_count: int
    nodes: list[GraphNodePublic]
    relationships: list[RelationshipPublic]


class DiscoverResult(BaseModel):
    created: int
    total: int
    ambiguous: int


class JoinPathStepPublic(BaseModel):
    relationship_id: UUID
    source_table_id: UUID
    target_table_id: UUID
    source_columns: list[str]
    target_columns: list[str]
    traverse: Literal["forward", "reverse"]
    cardinality: Cardinality
    declared_cardinality: Cardinality
    join_type: JoinType


class JoinPathPublic(BaseModel):
    steps: list[JoinPathStepPublic]


class JoinPathsPublic(BaseModel):
    status: PlanStatus
    source_table_id: UUID
    target_table_id: UUID
    reason: str | None
    paths: list[JoinPathPublic]
