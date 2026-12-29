"""API schemas for the Phase 06 retrieval advisor and citation viewer."""

from __future__ import annotations

from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from mindweave.retrieval.search import RetrievalStrategy


class RetrievalSearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: Annotated[str, StringConstraints(min_length=1, max_length=10_000)]
    strategy: RetrievalStrategy | Literal["auto"] = "auto"
    top_k: int = Field(default=5, ge=1, le=100)
    dataset: Annotated[str, StringConstraints(min_length=1, max_length=120)] | None = None


class RetrievalAdvicePublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    intent: str
    recommended_strategy: RetrievalStrategy | None
    reason: str
    alternatives: list[RetrievalStrategy]
    index_fields: list[str]


class RetrievalCitationPublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    citation_id: UUID
    rank: int
    score: float
    dataset_name: str
    table_name: str
    source_version: int
    column_name: str
    row_number: int
    locator: dict[str, str | int]
    excerpt: str
    coverage: Literal["complete", "partial"]


class RetrievalSearchResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str
    strategy: RetrievalStrategy
    advisor: RetrievalAdvicePublic
    collection_version: str
    total_chunks: int
    citations: list[RetrievalCitationPublic]


class CitationViewPublic(BaseModel):
    model_config = ConfigDict(extra="forbid")

    citation_id: UUID
    dataset_name: str
    table_name: str
    source_version: int
    column_name: str
    row_number: int
    locator: dict[str, str | int]
    excerpt: str
    redacted: bool
    metadata: dict[str, Any]
