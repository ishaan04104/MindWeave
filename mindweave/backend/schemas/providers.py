"""Provider configuration and chat execution contracts."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from mindweave.gateway.models import ProviderKind


class ProviderConfigRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    api_key: Annotated[str, StringConstraints(min_length=1, max_length=500)] | None = None
    base_url: Annotated[str, StringConstraints(min_length=1, max_length=500)] | None = None
    model: Annotated[str, StringConstraints(min_length=1, max_length=200)] | None = None
    enabled: bool = True


class ProviderPublic(BaseModel):
    provider: ProviderKind
    configured: bool
    enabled: bool
    model: str
    base_url: str
    requires_api_key: bool
    models: list[str]


class ProviderTestResponse(BaseModel):
    provider: ProviderKind
    ok: bool
    message: str
    model: str


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: Annotated[str, StringConstraints(min_length=1, max_length=50_000)]
    thread_id: UUID | None = None
    provider: ProviderKind | None = None
    model: Annotated[str, StringConstraints(min_length=1, max_length=200)] | None = None
    local_only: bool = True
    include_context: bool = True
    retrieval_strategy: str | None = None
    top_k: int | None = Field(default=None, ge=1, le=20)
    min_confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    use_cache: bool = True


class ChatCitation(BaseModel):
    dataset_name: str
    table_name: str
    excerpt: str
    score: float
    confidence: float = 0.0
    heading: str | None = None
    lexical_score: float | None = None
    semantic_score: float | None = None
    citation_id: UUID


class ChatResponse(BaseModel):
    thread_id: UUID
    provider: ProviderKind
    model: str
    content: str
    citations: list[ChatCitation] = Field(default_factory=list)
    cache_hit: bool = False
    guardrail_warnings: list[str] = Field(default_factory=list)
