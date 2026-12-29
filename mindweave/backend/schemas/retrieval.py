"""API schemas for RAG strategy, embeddings, chunking, search, benchmarks and citations."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from mindweave.retrieval.chunking import ChunkingStrategy
from mindweave.retrieval.embeddings import EmbeddingProvider
from mindweave.retrieval.search import RetrievalStrategy


class RetrievalSearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: Annotated[str, StringConstraints(min_length=1, max_length=10_000)]
    strategy: RetrievalStrategy | Literal["auto"] = "auto"
    top_k: int | None = Field(default=None, ge=1, le=100)
    dataset: Annotated[str, StringConstraints(min_length=1, max_length=120)] | None = None
    min_confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    rrf_k: int | None = Field(default=None, ge=1, le=500)
    per_index_k: int | None = Field(default=None, ge=1, le=200)
    semantic_weight: float | None = Field(default=None, ge=0.0, le=10.0)
    lexical_weight: float | None = Field(default=None, ge=0.0, le=10.0)
    chunking_strategy: ChunkingStrategy | None = None
    chunk_size: int | None = Field(default=None, ge=64, le=8_192)
    chunk_overlap: int | None = Field(default=None, ge=0, le=2_048)
    delimiter: str | None = Field(default=None, min_length=1, max_length=64)
    section_pattern: str | None = Field(default=None, max_length=256)
    rerank_enabled: bool | None = None
    use_index: bool = True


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
    confidence: float = 0.0
    lexical_score: float | None = None
    semantic_score: float | None = None
    lexical_rank: int | None = None
    semantic_rank: int | None = None
    dataset_name: str
    table_name: str
    source_version: int
    column_name: str
    row_number: int
    locator: dict[str, str | int]
    heading: str | None = None
    chunk_id: str | None = None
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
    index_id: UUID | None = None
    embedding_provider: str = "local_tfidf"
    embedding_model: str = "tfidf-hash-v1"
    chunking_strategy: ChunkingStrategy = ChunkingStrategy.FIXED
    min_confidence: float = 0.0
    rrf_k: int = 60
    filtered_out_count: int = 0
    used_vector_index: bool = False
    duration_ms: float = 0.0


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


class RagConfigPublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    workspace_id: UUID
    embedding_provider: EmbeddingProvider
    embedding_model: str
    chunking_strategy: ChunkingStrategy
    chunk_size: int
    chunk_overlap: int
    delimiter: str
    section_pattern: str | None
    retrieval_strategy: RetrievalStrategy | Literal["auto"]
    top_k: int
    per_index_k: int
    min_confidence: float
    rrf_k: int
    semantic_weight: float
    lexical_weight: float
    rerank_enabled: bool
    local_only: bool
    updated_at: datetime


class RagConfigUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    embedding_provider: EmbeddingProvider | None = None
    embedding_model: Annotated[str, StringConstraints(min_length=1, max_length=200)] | None = None
    chunking_strategy: ChunkingStrategy | None = None
    chunk_size: int | None = Field(default=None, ge=64, le=8_192)
    chunk_overlap: int | None = Field(default=None, ge=0, le=2_048)
    delimiter: Annotated[str, StringConstraints(min_length=1, max_length=64)] | None = None
    section_pattern: str | None = Field(default=None, max_length=256)
    retrieval_strategy: RetrievalStrategy | Literal["auto"] | None = None
    top_k: int | None = Field(default=None, ge=1, le=20)
    per_index_k: int | None = Field(default=None, ge=1, le=200)
    min_confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    rrf_k: int | None = Field(default=None, ge=1, le=500)
    semantic_weight: float | None = Field(default=None, ge=0.0, le=10.0)
    lexical_weight: float | None = Field(default=None, ge=0.0, le=10.0)
    rerank_enabled: bool | None = None
    local_only: bool | None = None


class EmbeddingProviderCatalogPublic(BaseModel):
    provider: EmbeddingProvider
    default_model: str
    default_url: str
    local: bool
    requires_api_key: bool
    configured: bool
    models: list[str]
    description: str


class RagIndexBuildRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    embedding_provider: EmbeddingProvider | None = None
    embedding_model: Annotated[str, StringConstraints(min_length=1, max_length=200)] | None = None
    chunking_strategy: ChunkingStrategy | None = None
    chunk_size: int | None = Field(default=None, ge=64, le=8_192)
    chunk_overlap: int | None = Field(default=None, ge=0, le=2_048)
    delimiter: Annotated[str, StringConstraints(min_length=1, max_length=64)] | None = None
    section_pattern: str | None = Field(default=None, max_length=256)
    local_only: bool | None = None


class RagIndexPublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    workspace_id: UUID
    agent_id: UUID | None = None
    status: str
    embedding_provider: str
    embedding_model: str
    embedding_dim: int
    chunking_strategy: str
    chunk_size: int
    chunk_overlap: int
    delimiter: str
    collection_version: str
    chunk_count: int
    dataset_count: int
    indexed_sources: list[dict[str, Any]] = Field(default_factory=list)
    duration_ms: float
    error: str | None
    created_at: datetime


class DocumentEmbeddingStatusPublic(BaseModel):
    dataset_id: UUID
    dataset_name: str
    current_version: int
    has_text_columns: bool
    status: Literal["embedded", "stale", "building", "failed", "not_embedded", "tabular_only"]
    indexed_version: int | None = None
    chunk_count: int = 0
    embedding_provider: str | None = None
    embedding_model: str | None = None
    chunking_strategy: str | None = None
    last_indexed_at: datetime | None = None
    error: str | None = None
    rag_names: list[str] = Field(default_factory=list)


class RagIndexStatusPublic(BaseModel):
    agent_id: UUID
    agent_name: str
    overall_status: Literal["embedded", "stale", "building", "failed", "not_embedded", "empty"]
    embedding_provider: str
    embedding_model: str
    chunking_strategy: str
    chunk_size: int
    chunk_overlap: int
    latest_index: RagIndexPublic | None = None
    documents: list[DocumentEmbeddingStatusPublic] = Field(default_factory=list)


class ChunkPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    chunking_strategy: ChunkingStrategy = ChunkingStrategy.SECTION
    chunk_size: int = Field(default=1200, ge=64, le=8_192)
    chunk_overlap: int = Field(default=160, ge=0, le=2_048)
    delimiter: Annotated[str, StringConstraints(min_length=1, max_length=64)] = "\n\n"
    section_pattern: str | None = Field(default=None, max_length=256)
    dataset: Annotated[str, StringConstraints(min_length=1, max_length=120)] | None = None
    limit: int = Field(default=20, ge=1, le=100)


class ChunkPreviewItem(BaseModel):
    chunk_id: str
    dataset_name: str
    table_name: str
    column_name: str
    row_number: int
    chunk_start: int
    chunk_end: int
    heading: str | None
    locator: dict[str, str | int]
    char_count: int
    token_count: int
    excerpt: str


class ChunkPreviewResponse(BaseModel):
    chunking_strategy: ChunkingStrategy
    total_chunks: int
    shown_chunks: int
    chunks: list[ChunkPreviewItem]


class IndexedChunkSummary(BaseModel):
    chunk_id: str
    dataset_name: str
    table_name: str
    source_version: int
    row_number: int
    column_name: str
    heading: str | None
    locator: dict[str, str | int]
    token_count: int
    excerpt: str


class BenchmarkCaseInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: Annotated[str, StringConstraints(min_length=1, max_length=2_000)]
    relevant_chunk_ids: list[str] = Field(min_length=1, max_length=50)


class BenchmarkRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, StringConstraints(min_length=1, max_length=160)] = "Six-way RAG benchmark"
    cases: list[BenchmarkCaseInput] = Field(min_length=1, max_length=200)
    top_k: int = Field(default=5, ge=1, le=20)
    rrf_k: int = Field(default=60, ge=1, le=500)
    per_index_k: int = Field(default=30, ge=1, le=200)
    min_confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    semantic_weight: float = Field(default=0.5, ge=0.0, le=10.0)
    lexical_weight: float = Field(default=0.5, ge=0.0, le=10.0)
    use_index: bool = True


class EvaluationRunPublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    workspace_id: UUID
    name: str
    collection_version: str
    top_k: int
    case_count: int
    config: dict[str, Any]
    results: dict[str, Any]
    created_at: datetime
