"""RAG strategy, embeddings, chunking, search, benchmarks and citation viewer endpoints."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status

from mindweave.analytics.errors import AnalyticsTargetNotFound, PlanLimitError, PlanValidationError
from mindweave.backend.auth.dependencies import AppSettings, DbSession
from mindweave.backend.retrieval.service import (
    build_rag_index,
    discover_provider_embedding_models,
    get_advice,
    get_or_create_rag_config,
    get_workspace_document_embedding_status,
    list_embedding_providers,
    list_evaluation_runs,
    list_indexed_chunks,
    list_rag_indexes,
    preview_chunks,
    run_workspace_benchmark,
    search,
    update_rag_config,
    view_citation,
)
from mindweave.backend.schemas.retrieval import (
    BenchmarkRunRequest,
    ChunkPreviewRequest,
    ChunkPreviewResponse,
    CitationViewPublic,
    DocumentEmbeddingStatusPublic,
    EmbeddingProviderCatalogPublic,
    EvaluationRunPublic,
    IndexedChunkSummary,
    RagConfigPublic,
    RagConfigUpdateRequest,
    RagIndexBuildRequest,
    RagIndexPublic,
    RetrievalAdvicePublic,
    RetrievalSearchRequest,
    RetrievalSearchResponse,
)
from mindweave.retrieval.embeddings import EmbeddingError, EmbeddingProvider
from mindweave.security.access import Permission, WorkspaceAccess, require_permission

router = APIRouter(prefix="/workspaces/{workspace_id}/retrieval", tags=["retrieval"])

CanReadRetrieval = Annotated[WorkspaceAccess, Depends(require_permission(Permission.DATASETS_READ))]
CanWriteRetrieval = Annotated[
    WorkspaceAccess, Depends(require_permission(Permission.DATASETS_WRITE))
]


@router.get("/advice", response_model=RetrievalAdvicePublic)
def retrieval_advice(
    access: CanReadRetrieval,
    question: str = Query(min_length=1, max_length=10_000),
) -> RetrievalAdvicePublic:
    """Recommend retrieval or keep a numerical question on the analytics path."""
    del access
    return get_advice(question)


@router.get("/config", response_model=RagConfigPublic)
def get_rag_config(access: CanReadRetrieval, db: DbSession) -> RagConfigPublic:
    """Return the workspace's active embedding model, chunking and RAG strategy."""
    return RagConfigPublic.model_validate(get_or_create_rag_config(db, access.workspace.id))


@router.put("/config", response_model=RagConfigPublic)
def save_rag_config(
    request: RagConfigUpdateRequest,
    access: CanWriteRetrieval,
    db: DbSession,
) -> RagConfigPublic:
    """Update chunking type, embedding model, top-K, min confidence and RRF parameters."""
    try:
        config = update_rag_config(
            db,
            workspace_id=access.workspace.id,
            user_id=access.user.id,
            payload=request,
        )
        return RagConfigPublic.model_validate(config)
    except PlanValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc


@router.get("/embedding-providers", response_model=list[EmbeddingProviderCatalogPublic])
def embedding_providers(
    access: CanReadRetrieval,
    db: DbSession,
) -> list[EmbeddingProviderCatalogPublic]:
    """List available embedding providers, models and credential readiness."""
    return list_embedding_providers(db, workspace_id=access.workspace.id, user_id=access.user.id)


@router.get("/embedding-providers/{provider}/models", response_model=list[str])
def embedding_provider_models(
    provider: EmbeddingProvider,
    access: CanReadRetrieval,
    db: DbSession,
    settings: AppSettings,
) -> list[str]:
    """Discover available embedding models from the selected provider."""
    try:
        return discover_provider_embedding_models(
            db,
            workspace_id=access.workspace.id,
            user_id=access.user.id,
            provider=provider,
            settings=settings,
        )
    except EmbeddingError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc


@router.post("/chunks/preview", response_model=ChunkPreviewResponse)
def chunk_preview(
    request: ChunkPreviewRequest,
    access: CanReadRetrieval,
    db: DbSession,
    settings: AppSettings,
) -> ChunkPreviewResponse:
    """Preview how workspace text splits under section, page, delimiter or fixed chunking."""
    try:
        return preview_chunks(
            db,
            workspace_id=access.workspace.id,
            storage_root=settings.storage_dir,
            settings=settings,
            request=request,
        )
    except PlanLimitError as exc:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail=str(exc)
        ) from exc
    except PlanValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc


@router.post("/index", response_model=RagIndexPublic, status_code=status.HTTP_201_CREATED)
def build_index(
    access: CanWriteRetrieval,
    db: DbSession,
    settings: AppSettings,
    request: RagIndexBuildRequest | None = None,
) -> RagIndexPublic:
    """Build and persist a chunk + L2-normalised embedding vector index."""
    try:
        index = build_rag_index(
            db,
            workspace_id=access.workspace.id,
            user_id=access.user.id,
            storage_root=settings.storage_dir,
            settings=settings,
            request=request,
        )
        return RagIndexPublic.model_validate(index)
    except PlanLimitError as exc:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail=str(exc)
        ) from exc
    except PlanValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    except EmbeddingError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc


@router.get("/document-status", response_model=list[DocumentEmbeddingStatusPublic])
def document_embedding_status(
    access: CanReadRetrieval,
    db: DbSession,
) -> list[DocumentEmbeddingStatusPublic]:
    """Return explicit embedded/stale/building/failed/not_embedded state for every document."""
    return get_workspace_document_embedding_status(db, access.workspace.id)


@router.get("/indexes", response_model=list[RagIndexPublic])
def list_indexes(
    access: CanReadRetrieval,
    db: DbSession,
    limit: int = Query(default=20, ge=1, le=100),
) -> list[RagIndexPublic]:
    """List recent workspace RAG index snapshots."""
    return [
        RagIndexPublic.model_validate(item)
        for item in list_rag_indexes(db, access.workspace.id, limit=limit)
    ]


@router.get("/chunks", response_model=list[IndexedChunkSummary])
def list_chunks(
    access: CanReadRetrieval,
    db: DbSession,
    settings: AppSettings,
    limit: int = Query(default=50, ge=1, le=200),
) -> list[IndexedChunkSummary]:
    """Inspect active chunk IDs and excerpts for RAG debugging and benchmark labelling."""
    return list_indexed_chunks(
        db,
        workspace_id=access.workspace.id,
        storage_root=settings.storage_dir,
        settings=settings,
        limit=limit,
    )


@router.post("/search", response_model=RetrievalSearchResponse)
def retrieval_search(
    request: RetrievalSearchRequest,
    access: CanReadRetrieval,
    db: DbSession,
    settings: AppSettings,
) -> RetrievalSearchResponse:
    """Search active workspace text using lexical, semantic, or hybrid RRF retrieval."""
    try:
        return search(
            db,
            workspace_id=access.workspace.id,
            user_id=access.user.id,
            query=request.query,
            strategy=request.strategy,
            top_k=request.top_k,
            storage_root=settings.storage_dir,
            settings=settings,
            dataset_name=request.dataset,
            min_confidence=request.min_confidence,
            rrf_k=request.rrf_k,
            per_index_k=request.per_index_k,
            semantic_weight=request.semantic_weight,
            lexical_weight=request.lexical_weight,
            chunking_strategy=request.chunking_strategy,
            chunk_size=request.chunk_size,
            chunk_overlap=request.chunk_overlap,
            delimiter=request.delimiter,
            section_pattern=request.section_pattern,
            rerank_enabled=request.rerank_enabled,
            use_index=request.use_index,
        )
    except PlanLimitError as exc:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail=str(exc)
        ) from exc
    except PlanValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc


@router.post("/benchmark", response_model=EvaluationRunPublic, status_code=status.HTTP_201_CREATED)
def run_benchmark_endpoint(
    request: BenchmarkRunRequest,
    access: CanWriteRetrieval,
    db: DbSession,
    settings: AppSettings,
) -> EvaluationRunPublic:
    """Run and persist a six-way retrieval benchmark over labelled workspace cases."""
    try:
        run = run_workspace_benchmark(
            db,
            workspace_id=access.workspace.id,
            user_id=access.user.id,
            storage_root=settings.storage_dir,
            settings=settings,
            request=request,
        )
        return EvaluationRunPublic.model_validate(run)
    except PlanValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    except EmbeddingError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc


@router.get("/benchmarks", response_model=list[EvaluationRunPublic])
def list_benchmarks(
    access: CanReadRetrieval,
    db: DbSession,
    limit: int = Query(default=20, ge=1, le=100),
) -> list[EvaluationRunPublic]:
    """List saved six-way retrieval benchmark runs."""
    return [
        EvaluationRunPublic.model_validate(item)
        for item in list_evaluation_runs(db, access.workspace.id, limit=limit)
    ]


@router.get("/citations/{citation_id}", response_model=CitationViewPublic)
def citation_view(
    citation_id: UUID,
    access: CanReadRetrieval,
    db: DbSession,
    settings: AppSettings,
) -> CitationViewPublic:
    """Resolve a citation only after rechecking workspace ownership and source coordinates."""
    try:
        return view_citation(
            db,
            workspace_id=access.workspace.id,
            citation_id=citation_id,
            storage_root=settings.storage_dir,
        )
    except AnalyticsTargetNotFound as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
