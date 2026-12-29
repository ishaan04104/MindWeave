"""Workspace-scoped RAG strategy, chunking, embedding indexing, search and citations."""

from __future__ import annotations

import hashlib
import re
import time
from collections import defaultdict
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import numpy as np
import pyarrow.parquet as pq
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload

from mindweave.analytics.errors import AnalyticsTargetNotFound, PlanLimitError, PlanValidationError
from mindweave.backend.config import Settings
from mindweave.backend.models import (
    Dataset,
    DatasetStatus,
    DatasetTable,
    DatasetVersion,
    DeployedAgent,
    EvaluationRun,
    ProviderCredential,
    RagChunkVector,
    RagIndex,
    RetrievalCitation,
    WorkspaceRagConfig,
)
from mindweave.backend.schemas.retrieval import (
    BenchmarkRunRequest,
    ChunkPreviewItem,
    ChunkPreviewRequest,
    ChunkPreviewResponse,
    CitationViewPublic,
    DocumentEmbeddingStatusPublic,
    EmbeddingProviderCatalogPublic,
    IndexedChunkSummary,
    RagConfigUpdateRequest,
    RagIndexBuildRequest,
    RagIndexPublic,
    RagIndexStatusPublic,
    RetrievalAdvicePublic,
    RetrievalCitationPublic,
    RetrievalSearchResponse,
)
from mindweave.backend.security.service import record_event
from mindweave.ingestion.storage import resolve_storage_path
from mindweave.ingestion.types import ColumnType, Sensitivity, TableKind
from mindweave.retrieval.advisor import RetrievalAdvice, advise
from mindweave.retrieval.benchmark import BenchmarkCase, run_benchmark
from mindweave.retrieval.chunking import (
    ChunkingConfig,
    ChunkingStrategy,
    chunk_text,
    estimate_tokens,
)
from mindweave.retrieval.embeddings import (
    EMBEDDING_PROVIDER_SPECS,
    EmbeddingError,
    EmbeddingProvider,
    cosine_scores,
    discover_embedding_models,
    embed_local_tfidf,
    embed_texts,
    pack_vector,
    unpack_vector,
)
from mindweave.retrieval.search import (
    RetrievalChunk,
    RetrievalStrategy,
    search_chunks,
)
from mindweave.security.credentials import decrypt_secret

_ACTIVE_STATUSES = (DatasetStatus.READY, DatasetStatus.NEEDS_REVIEW)
_INDEXABLE_DOCUMENT_COLUMNS = frozenset(
    {"text", "description", "notes", "comment", "remarks", "summary", "body", "resolution"}
)


def _active_tables(db: Session, workspace_id: UUID) -> list[DatasetTable]:
    stmt = (
        select(DatasetTable)
        .join(DatasetVersion, DatasetTable.version_id == DatasetVersion.id)
        .join(Dataset, DatasetVersion.dataset_id == Dataset.id)
        .where(
            Dataset.workspace_id == workspace_id,
            DatasetVersion.version == Dataset.version,
            DatasetVersion.status.in_(_ACTIVE_STATUSES),
        )
        .options(
            joinedload(DatasetTable.version).joinedload(DatasetVersion.dataset),
            selectinload(DatasetTable.columns),
        )
        .order_by(Dataset.name, DatasetTable.ordinal, DatasetTable.id)
    )
    return list(db.scalars(stmt))


def _safe_columns(table: DatasetTable) -> list[str]:
    return [
        column.name
        for column in table.columns
        if column.inferred_type is ColumnType.STRING
        and column.sensitivity is not Sensitivity.SENSITIVE
        and (
            table.kind is TableKind.DOCUMENT
            or column.name.casefold() in _INDEXABLE_DOCUMENT_COLUMNS
        )
    ]


def _collection_version(tables: list[DatasetTable]) -> str:
    value = "|".join(
        f"{table.id}:{table.version.version}:{table.version.fingerprint}" for table in tables
    )
    return hashlib.sha256(value.encode()).hexdigest()[:16]


def _validate_section_pattern(pattern: str | None) -> None:
    if not pattern:
        return
    try:
        re.compile(pattern, re.MULTILINE)
    except re.error as exc:
        raise PlanValidationError(f"Invalid section_pattern regex: {exc}") from exc


def get_or_create_rag_config(db: Session, workspace_id: UUID) -> WorkspaceRagConfig:
    config = db.scalar(
        select(WorkspaceRagConfig).where(WorkspaceRagConfig.workspace_id == workspace_id)
    )
    if config is not None:
        return config
    config = WorkspaceRagConfig(workspace_id=workspace_id)
    db.add(config)
    db.commit()
    db.refresh(config)
    return config


def update_rag_config(
    db: Session,
    *,
    workspace_id: UUID,
    user_id: UUID,
    payload: RagConfigUpdateRequest,
) -> WorkspaceRagConfig:
    config = get_or_create_rag_config(db, workspace_id)
    fields = payload.model_fields_set

    new_chunk_size = payload.chunk_size if payload.chunk_size is not None else config.chunk_size
    new_overlap = (
        payload.chunk_overlap if payload.chunk_overlap is not None else config.chunk_overlap
    )
    if new_overlap >= new_chunk_size:
        raise PlanValidationError("chunk_overlap must be smaller than chunk_size")

    if "section_pattern" in fields:
        _validate_section_pattern(payload.section_pattern)

    new_provider = (
        payload.embedding_provider
        if payload.embedding_provider is not None
        else EmbeddingProvider(config.embedding_provider)
    )
    new_local_only = payload.local_only if payload.local_only is not None else config.local_only
    if new_local_only and not EMBEDDING_PROVIDER_SPECS[new_provider].local:
        raise PlanValidationError(
            f"Local-only policy blocks remote embedding provider '{new_provider.value}'. "
            "Use 'local_tfidf' or 'ollama', or disable local_only."
        )

    if payload.embedding_provider is not None:
        config.embedding_provider = payload.embedding_provider.value
        if payload.embedding_model is None:
            config.embedding_model = EMBEDDING_PROVIDER_SPECS[
                payload.embedding_provider
            ].default_model
    if payload.embedding_model is not None:
        config.embedding_model = payload.embedding_model
    if payload.chunking_strategy is not None:
        config.chunking_strategy = payload.chunking_strategy.value
    if payload.chunk_size is not None:
        config.chunk_size = payload.chunk_size
    if payload.chunk_overlap is not None:
        config.chunk_overlap = payload.chunk_overlap
    if payload.delimiter is not None:
        config.delimiter = payload.delimiter
    if "section_pattern" in fields:
        config.section_pattern = payload.section_pattern or None
    if payload.retrieval_strategy is not None:
        config.retrieval_strategy = str(payload.retrieval_strategy)
    if payload.top_k is not None:
        config.top_k = payload.top_k
    if payload.per_index_k is not None:
        config.per_index_k = payload.per_index_k
    if payload.min_confidence is not None:
        config.min_confidence = payload.min_confidence
    if payload.rrf_k is not None:
        config.rrf_k = payload.rrf_k
    if payload.semantic_weight is not None:
        config.semantic_weight = payload.semantic_weight
    if payload.lexical_weight is not None:
        config.lexical_weight = payload.lexical_weight
    if payload.rerank_enabled is not None:
        config.rerank_enabled = payload.rerank_enabled
    if payload.local_only is not None:
        config.local_only = payload.local_only

    db.commit()
    db.refresh(config)
    record_event(
        db,
        workspace_id=workspace_id,
        user_id=user_id,
        event_type="rag.config_updated",
        outcome="allowed",
        metadata={
            "embedding_provider": config.embedding_provider,
            "embedding_model": config.embedding_model,
            "chunking_strategy": config.chunking_strategy,
            "retrieval_strategy": config.retrieval_strategy,
            "top_k": config.top_k,
            "min_confidence": config.min_confidence,
            "rrf_k": config.rrf_k,
        },
    )
    return config


def _credential_for_embedding(
    db: Session,
    workspace_id: UUID,
    user_id: UUID,
    provider: EmbeddingProvider,
) -> ProviderCredential | None:
    if provider is EmbeddingProvider.LOCAL_TFIDF:
        return None
    mapped = "groq" if provider is EmbeddingProvider.OPENAI_COMPATIBLE else provider.value
    cred = db.scalar(
        select(ProviderCredential).where(
            ProviderCredential.workspace_id == workspace_id,
            ProviderCredential.user_id == user_id,
            ProviderCredential.provider == mapped,
        )
    )
    return cred


def _resolve_embedding_connection(
    db: Session,
    workspace_id: UUID,
    user_id: UUID,
    provider: EmbeddingProvider,
    settings: Settings,
) -> tuple[str, str | None]:
    spec = EMBEDDING_PROVIDER_SPECS[provider]
    if provider is EmbeddingProvider.LOCAL_TFIDF:
        return spec.default_url, None
    cred = _credential_for_embedding(db, workspace_id, user_id, provider)
    base_url = spec.default_url
    if cred and cred.base_url and provider is not EmbeddingProvider.HUGGINGFACE:
        base_url = cred.base_url
    api_key = (
        decrypt_secret(cred.encrypted_api_key, settings)
        if cred and cred.encrypted_api_key
        else None
    )
    return base_url.rstrip("/"), api_key


def list_embedding_providers(
    db: Session,
    *,
    workspace_id: UUID,
    user_id: UUID,
) -> list[EmbeddingProviderCatalogPublic]:
    catalog: list[EmbeddingProviderCatalogPublic] = []
    for provider, spec in EMBEDDING_PROVIDER_SPECS.items():
        if not spec.requires_api_key:
            configured = True
        else:
            cred = _credential_for_embedding(db, workspace_id, user_id, provider)
            configured = bool(cred and cred.encrypted_api_key)
        catalog.append(
            EmbeddingProviderCatalogPublic(
                provider=provider,
                default_model=spec.default_model,
                default_url=spec.default_url,
                local=spec.local,
                requires_api_key=spec.requires_api_key,
                configured=configured,
                models=list(spec.models),
                description=spec.description,
            )
        )
    return catalog


def discover_provider_embedding_models(
    db: Session,
    *,
    workspace_id: UUID,
    user_id: UUID,
    provider: EmbeddingProvider,
    settings: Settings,
) -> list[str]:
    base_url, api_key = _resolve_embedding_connection(db, workspace_id, user_id, provider, settings)
    return discover_embedding_models(provider, base_url=base_url, api_key=api_key)


def build_chunks(
    tables: list[DatasetTable],
    *,
    storage_root: Path,
    settings: Settings,
    dataset_name: str | None = None,
    chunking_config: ChunkingConfig | None = None,
) -> list[RetrievalChunk]:
    """Build bounded local chunks from safe text columns in active tables."""
    config = chunking_config or ChunkingConfig(
        strategy=ChunkingStrategy.FIXED,
        chunk_size=settings.retrieval_chunk_chars,
        chunk_overlap=settings.retrieval_chunk_overlap_chars,
    )
    chunks: list[RetrievalChunk] = []
    selected = [
        table
        for table in tables
        if dataset_name is None or table.version.dataset.name.casefold() == dataset_name.casefold()
    ]
    for table in selected:
        columns = _safe_columns(table)
        if not columns:
            continue
        path = resolve_storage_path(storage_root, table.parquet_path)
        read_columns = list(columns)
        if any(column.name == "page_number" for column in table.columns):
            read_columns.append("page_number")
        try:
            rows = pq.read_table(str(path), columns=read_columns).to_pylist()
        except (OSError, ValueError, RuntimeError) as exc:
            raise PlanValidationError(f"Unable to read retrieval source '{table.name}'") from exc
        for row_number, row in enumerate(rows):
            for column_name in columns:
                value = row.get(column_name)
                if not isinstance(value, str) or not value.strip():
                    continue
                locator: dict[str, str | int] = {"row": row_number + 1}
                page = row.get("page_number")
                if isinstance(page, int):
                    locator["page"] = page
                try:
                    segments = chunk_text(value, config)
                except ValueError as exc:
                    raise PlanValidationError(str(exc)) from exc
                for chunk_index, seg in enumerate(segments):
                    chunk_id = f"{table.id}:{row_number}:{column_name}:{chunk_index}"
                    chunks.append(
                        RetrievalChunk(
                            chunk_id=chunk_id,
                            text=seg.text,
                            table_id=str(table.id),
                            dataset_name=table.version.dataset.name,
                            table_name=table.name,
                            version=table.version.version,
                            row_number=row_number,
                            column_name=column_name,
                            chunk_start=seg.start,
                            chunk_end=seg.end,
                            locator=dict(locator),
                            heading=seg.heading,
                        )
                    )
                    if len(chunks) > settings.retrieval_max_chunks:
                        raise PlanLimitError(
                            f"Retrieval index exceeds {settings.retrieval_max_chunks:,} chunks"
                        )
    return chunks


def preview_chunks(
    db: Session,
    *,
    workspace_id: UUID,
    storage_root: Path,
    settings: Settings,
    request: ChunkPreviewRequest,
) -> ChunkPreviewResponse:
    if request.chunk_overlap >= request.chunk_size:
        raise PlanValidationError("chunk_overlap must be smaller than chunk_size")
    _validate_section_pattern(request.section_pattern)
    tables = _active_tables(db, workspace_id)
    chunk_cfg = ChunkingConfig(
        strategy=request.chunking_strategy,
        chunk_size=request.chunk_size,
        chunk_overlap=request.chunk_overlap,
        delimiter=request.delimiter,
        section_pattern=request.section_pattern,
    )
    chunks = build_chunks(
        tables,
        storage_root=storage_root,
        settings=settings,
        dataset_name=request.dataset,
        chunking_config=chunk_cfg,
    )
    shown = chunks[: request.limit]
    return ChunkPreviewResponse(
        chunking_strategy=request.chunking_strategy,
        total_chunks=len(chunks),
        shown_chunks=len(shown),
        chunks=[
            ChunkPreviewItem(
                chunk_id=item.chunk_id,
                dataset_name=item.dataset_name,
                table_name=item.table_name,
                column_name=item.column_name,
                row_number=item.row_number + 1,
                chunk_start=item.chunk_start,
                chunk_end=item.chunk_end,
                heading=item.heading,
                locator=item.locator,
                char_count=len(item.text),
                token_count=estimate_tokens(item.text),
                excerpt=item.text[:600],
            )
            for item in shown
        ],
    )


def build_rag_index(
    db: Session,
    *,
    workspace_id: UUID,
    user_id: UUID,
    storage_root: Path,
    settings: Settings,
    request: RagIndexBuildRequest | None = None,
    agent_id: UUID | None = None,
    selected_datasets: list[str] | None = None,
) -> RagIndex:
    started = time.perf_counter()
    config = get_or_create_rag_config(db, workspace_id)
    req = request or RagIndexBuildRequest()

    provider = req.embedding_provider or EmbeddingProvider(config.embedding_provider)
    model = req.embedding_model or (
        EMBEDDING_PROVIDER_SPECS[provider].default_model
        if req.embedding_provider and req.embedding_provider.value != config.embedding_provider
        else config.embedding_model
    )
    chunk_strategy = req.chunking_strategy or ChunkingStrategy(config.chunking_strategy)
    chunk_size = req.chunk_size if req.chunk_size is not None else config.chunk_size
    chunk_overlap = req.chunk_overlap if req.chunk_overlap is not None else config.chunk_overlap
    delimiter = req.delimiter if req.delimiter is not None else config.delimiter
    section_pattern = (
        req.section_pattern if req.section_pattern is not None else config.section_pattern
    )
    local_only = req.local_only if req.local_only is not None else config.local_only

    if chunk_overlap >= chunk_size:
        raise PlanValidationError("chunk_overlap must be smaller than chunk_size")
    _validate_section_pattern(section_pattern)
    if local_only and not EMBEDDING_PROVIDER_SPECS[provider].local:
        raise PlanValidationError(
            f"Local-only policy blocks remote embedding provider '{provider.value}'."
        )

    all_tables = _active_tables(db, workspace_id)
    if selected_datasets:
        allowed = {name.casefold() for name in selected_datasets}
        tables = [t for t in all_tables if t.version.dataset.name.casefold() in allowed]
    else:
        tables = all_tables

    if not EMBEDDING_PROVIDER_SPECS[provider].local:
        blocked = [
            table.version.dataset.name
            for table in tables
            if not table.version.external_processing_allowed
        ]
        if blocked:
            names = ", ".join(sorted(set(blocked))[:5])
            raise PlanValidationError(
                f"External embedding blocked for unreviewed dataset(s): {names}. "
                "Approve external processing on each dataset version or use a local embedder."
            )

    collection_version = _collection_version(tables)
    chunk_cfg = ChunkingConfig(
        strategy=chunk_strategy,
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        delimiter=delimiter,
        section_pattern=section_pattern,
    )
    chunks = build_chunks(
        tables,
        storage_root=storage_root,
        settings=settings,
        chunking_config=chunk_cfg,
    )
    dataset_count = len({item.dataset_name for item in chunks})

    # Track per-dataset version & chunk count snapshot for exact status reporting.
    per_ds_chunks: defaultdict[str, int] = defaultdict(int)
    for item in chunks:
        per_ds_chunks[item.dataset_name] += 1
    seen_ds: dict[str, dict[str, Any]] = {}
    for table in tables:
        ds = table.version.dataset
        if ds.name not in seen_ds:
            seen_ds[ds.name] = {
                "dataset_id": str(ds.id),
                "dataset_name": ds.name,
                "version": table.version.version,
                "fingerprint": table.version.fingerprint,
                "chunk_count": per_ds_chunks.get(ds.name, 0),
            }
    indexed_sources = list(seen_ds.values())

    index = RagIndex(
        workspace_id=workspace_id,
        agent_id=agent_id,
        status="building",
        embedding_provider=provider.value,
        embedding_model=model,
        embedding_dim=0,
        chunking_strategy=chunk_strategy.value,
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        delimiter=delimiter,
        collection_version=collection_version,
        chunk_count=len(chunks),
        dataset_count=dataset_count,
        indexed_sources=indexed_sources,
        created_by_id=user_id,
    )
    db.add(index)
    db.flush()

    try:
        texts = [item.text for item in chunks]
        if texts:
            base_url, api_key = _resolve_embedding_connection(
                db, workspace_id, user_id, provider, settings
            )
            vectors = embed_texts(
                provider,
                model,
                texts,
                base_url=base_url,
                api_key=api_key,
                corpus_texts=texts,
            )
            dim = int(vectors[0].size) if vectors else 0
            index.embedding_dim = dim
            for chunk, vec in zip(chunks, vectors, strict=True):
                db.add(
                    RagChunkVector(
                        index_id=index.id,
                        workspace_id=workspace_id,
                        table_id=UUID(chunk.table_id),
                        chunk_id=chunk.chunk_id,
                        dataset_name=chunk.dataset_name,
                        table_name=chunk.table_name,
                        source_version=chunk.version,
                        row_number=chunk.row_number,
                        column_name=chunk.column_name,
                        chunk_index=int(chunk.chunk_id.rsplit(":", 1)[-1]),
                        chunk_start=chunk.chunk_start,
                        chunk_end=chunk.chunk_end,
                        heading=chunk.heading,
                        locator=dict(chunk.locator),
                        token_count=estimate_tokens(chunk.text),
                        content_hash=hashlib.sha256(chunk.text.encode()).hexdigest(),
                        embedding_dim=dim,
                        embedding_blob=pack_vector(vec),
                    )
                )
        index.status = "ready"
        index.duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
        db.commit()
        db.refresh(index)
    except EmbeddingError as exc:
        index.status = "failed"
        index.error = str(exc)[:500]
        index.duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
        db.commit()
        db.refresh(index)
        raise

    record_event(
        db,
        workspace_id=workspace_id,
        user_id=user_id,
        event_type="rag.index_built",
        outcome="allowed",
        metadata={
            "index_id": str(index.id),
            "embedding_provider": index.embedding_provider,
            "embedding_model": index.embedding_model,
            "chunking_strategy": index.chunking_strategy,
            "chunk_count": index.chunk_count,
        },
    )
    return index


def list_rag_indexes(db: Session, workspace_id: UUID, limit: int = 20) -> list[RagIndex]:
    return list(
        db.scalars(
            select(RagIndex)
            .where(RagIndex.workspace_id == workspace_id)
            .order_by(RagIndex.created_at.desc())
            .limit(limit)
        )
    )


def _latest_matching_index(
    db: Session,
    *,
    workspace_id: UUID,
    collection_version: str,
    embedding_provider: str,
    embedding_model: str,
    chunking_strategy: str,
    agent_id: UUID | None = None,
) -> RagIndex | None:
    clauses = [
        RagIndex.workspace_id == workspace_id,
        RagIndex.status == "ready",
        RagIndex.collection_version == collection_version,
        RagIndex.embedding_provider == embedding_provider,
        RagIndex.embedding_model == embedding_model,
        RagIndex.chunking_strategy == chunking_strategy,
    ]
    if agent_id is not None:
        clauses.append(RagIndex.agent_id == agent_id)
    else:
        clauses.append(RagIndex.agent_id.is_(None))
    return db.scalar(select(RagIndex).where(*clauses).order_by(RagIndex.created_at.desc()).limit(1))


def get_workspace_document_embedding_status(
    db: Session,
    workspace_id: UUID,
) -> list[DocumentEmbeddingStatusPublic]:
    """Return explicit per-document embedding state across workspace & RAG indexes."""
    tables = _active_tables(db, workspace_id)
    by_dataset: dict[UUID, dict[str, Any]] = {}
    for table in tables:
        ds = table.version.dataset
        entry = by_dataset.setdefault(
            ds.id,
            {
                "dataset_id": ds.id,
                "dataset_name": ds.name,
                "current_version": table.version.version,
                "fingerprint": table.version.fingerprint,
                "has_text_columns": False,
            },
        )
        if _safe_columns(table):
            entry["has_text_columns"] = True

    indexes = list(
        db.scalars(
            select(RagIndex)
            .where(RagIndex.workspace_id == workspace_id)
            .order_by(RagIndex.created_at.desc())
        )
    )
    agent_map = {
        agent.id: agent.name
        for agent in db.scalars(
            select(DeployedAgent).where(DeployedAgent.workspace_id == workspace_id)
        )
    }

    results: list[DocumentEmbeddingStatusPublic] = []
    for ds_id, info in by_dataset.items():
        ds_name = str(info["dataset_name"])
        has_text = bool(info["has_text_columns"])
        current_ver = int(info["current_version"])
        current_fp = str(info["fingerprint"])

        # Find all indexes touching this dataset.
        matching_latest: RagIndex | None = None
        matched_src: dict[str, Any] | None = None
        rag_names: list[str] = []
        for idx in indexes:
            src = next(
                (
                    s
                    for s in (idx.indexed_sources or [])
                    if s.get("dataset_id") == str(ds_id) or s.get("dataset_name") == ds_name
                ),
                None,
            )
            if src is None:
                continue
            if idx.status == "ready" and idx.agent_id and idx.agent_id in agent_map:
                name = agent_map[idx.agent_id]
                if name not in rag_names:
                    rag_names.append(name)
            if matching_latest is None:
                matching_latest = idx
                matched_src = src

        if not has_text:
            status_val: Any = "tabular_only"
            results.append(
                DocumentEmbeddingStatusPublic(
                    dataset_id=ds_id,
                    dataset_name=ds_name,
                    current_version=current_ver,
                    has_text_columns=False,
                    status=status_val,
                )
            )
            continue

        if matching_latest is None or matched_src is None:
            status_val = "not_embedded"
            results.append(
                DocumentEmbeddingStatusPublic(
                    dataset_id=ds_id,
                    dataset_name=ds_name,
                    current_version=current_ver,
                    has_text_columns=True,
                    status=status_val,
                )
            )
            continue

        if matching_latest.status == "building":
            status_val = "building"
        elif matching_latest.status == "failed":
            status_val = "failed"
        elif (
            matched_src.get("version") == current_ver
            and matched_src.get("fingerprint") == current_fp
        ):
            status_val = "embedded"
        else:
            status_val = "stale"

        results.append(
            DocumentEmbeddingStatusPublic(
                dataset_id=ds_id,
                dataset_name=ds_name,
                current_version=current_ver,
                has_text_columns=True,
                status=status_val,
                indexed_version=(
                    int(matched_src["version"])
                    if isinstance(matched_src.get("version"), int)
                    else None
                ),
                chunk_count=int(matched_src.get("chunk_count") or 0),
                embedding_provider=matching_latest.embedding_provider,
                embedding_model=matching_latest.embedding_model,
                chunking_strategy=matching_latest.chunking_strategy,
                last_indexed_at=matching_latest.created_at,
                error=matching_latest.error,
                rag_names=rag_names,
            )
        )
    results.sort(key=lambda item: item.dataset_name.casefold())
    return results


def get_rag_index_status(
    db: Session,
    *,
    workspace_id: UUID,
    agent: DeployedAgent,
) -> RagIndexStatusPublic:
    """Return exact index & per-document embedding state for one individual RAG deployment."""
    all_tables = _active_tables(db, workspace_id)
    if agent.selected_datasets:
        allowed = {n.casefold() for n in agent.selected_datasets}
        tables = [t for t in all_tables if t.version.dataset.name.casefold() in allowed]
    else:
        tables = all_tables

    latest = db.scalar(
        select(RagIndex)
        .where(RagIndex.workspace_id == workspace_id, RagIndex.agent_id == agent.id)
        .order_by(RagIndex.created_at.desc())
        .limit(1)
    )
    src_map = {str(s.get("dataset_name")): s for s in (latest.indexed_sources if latest else [])}

    by_ds: dict[UUID, dict[str, Any]] = {}
    for table in tables:
        ds = table.version.dataset
        entry = by_ds.setdefault(
            ds.id,
            {
                "dataset_id": ds.id,
                "dataset_name": ds.name,
                "current_version": table.version.version,
                "fingerprint": table.version.fingerprint,
                "has_text_columns": False,
            },
        )
        if _safe_columns(table):
            entry["has_text_columns"] = True

    config_matches = (
        latest is not None
        and latest.embedding_provider == agent.embedding_provider
        and latest.embedding_model == agent.embedding_model
        and latest.chunking_strategy == agent.chunking_strategy
        and latest.chunk_size == agent.chunk_size
        and latest.chunk_overlap == agent.chunk_overlap
    )

    docs: list[DocumentEmbeddingStatusPublic] = []
    for ds_id, info in by_ds.items():
        name = str(info["dataset_name"])
        has_text = bool(info["has_text_columns"])
        cur_ver = int(info["current_version"])
        cur_fp = str(info["fingerprint"])
        if not has_text:
            docs.append(
                DocumentEmbeddingStatusPublic(
                    dataset_id=ds_id,
                    dataset_name=name,
                    current_version=cur_ver,
                    has_text_columns=False,
                    status="tabular_only",
                )
            )
            continue
        src = src_map.get(name)
        if latest is None or src is None:
            st: Any = "not_embedded"
        elif latest.status == "building":
            st = "building"
        elif latest.status == "failed":
            st = "failed"
        elif config_matches and src.get("version") == cur_ver and src.get("fingerprint") == cur_fp:
            st = "embedded"
        else:
            st = "stale"
        docs.append(
            DocumentEmbeddingStatusPublic(
                dataset_id=ds_id,
                dataset_name=name,
                current_version=cur_ver,
                has_text_columns=True,
                status=st,
                indexed_version=(
                    int(src["version"]) if src and isinstance(src.get("version"), int) else None
                ),
                chunk_count=int(src.get("chunk_count") or 0) if src else 0,
                embedding_provider=latest.embedding_provider if latest else None,
                embedding_model=latest.embedding_model if latest else None,
                chunking_strategy=latest.chunking_strategy if latest else None,
                last_indexed_at=latest.created_at if latest else None,
                error=latest.error if latest else None,
                rag_names=[agent.name] if st == "embedded" else [],
            )
        )

    text_docs = [d for d in docs if d.has_text_columns]
    if not text_docs:
        overall: Any = "empty"
    elif latest is None:
        overall = "not_embedded"
    elif latest.status == "building":
        overall = "building"
    elif latest.status == "failed":
        overall = "failed"
    elif all(d.status == "embedded" for d in text_docs):
        overall = "embedded"
    elif any(d.status in {"embedded", "stale"} for d in text_docs):
        overall = "stale"
    else:
        overall = "not_embedded"

    return RagIndexStatusPublic(
        agent_id=agent.id,
        agent_name=agent.name,
        overall_status=overall,
        embedding_provider=agent.embedding_provider,
        embedding_model=agent.embedding_model,
        chunking_strategy=agent.chunking_strategy,
        chunk_size=agent.chunk_size,
        chunk_overlap=agent.chunk_overlap,
        latest_index=RagIndexPublic.model_validate(latest) if latest else None,
        documents=docs,
    )


def _hydrate_indexed_chunks(
    db: Session,
    *,
    index: RagIndex,
    tables: list[DatasetTable],
    storage_root: Path,
    dataset_name: str | None = None,
) -> tuple[list[RetrievalChunk], np.ndarray]:
    rows = list(
        db.scalars(
            select(RagChunkVector)
            .where(RagChunkVector.index_id == index.id)
            .order_by(RagChunkVector.chunk_id)
        )
    )
    if dataset_name is not None:
        rows = [r for r in rows if r.dataset_name.casefold() == dataset_name.casefold()]
    if not rows:
        return [], np.zeros((0, index.embedding_dim or 1), dtype=np.float32)

    table_map = {str(table.id): table for table in tables}
    by_table: defaultdict[str, list[RagChunkVector]] = defaultdict(list)
    for row in rows:
        by_table[str(row.table_id)].append(row)

    parquet_cache: dict[str, list[dict[str, Any]]] = {}
    for table_id, items in by_table.items():
        table = table_map.get(table_id)
        if table is None:
            continue
        safe = set(_safe_columns(table))
        needed_cols = sorted({item.column_name for item in items if item.column_name in safe})
        if not needed_cols:
            continue
        path = resolve_storage_path(storage_root, table.parquet_path)
        try:
            parquet_cache[table_id] = pq.read_table(str(path), columns=needed_cols).to_pylist()
        except (OSError, ValueError, RuntimeError):
            parquet_cache[table_id] = []

    chunks: list[RetrievalChunk] = []
    vectors: list[np.ndarray] = []
    for item in rows:
        table_id = str(item.table_id)
        table_rows = parquet_cache.get(table_id)
        if not table_rows or not 0 <= item.row_number < len(table_rows):
            continue
        raw = table_rows[item.row_number].get(item.column_name)
        if not isinstance(raw, str):
            continue
        text = raw[item.chunk_start : item.chunk_end]
        if not text.strip():
            continue
        chunks.append(
            RetrievalChunk(
                chunk_id=item.chunk_id,
                text=text,
                table_id=table_id,
                dataset_name=item.dataset_name,
                table_name=item.table_name,
                version=item.source_version,
                row_number=item.row_number,
                column_name=item.column_name,
                chunk_start=item.chunk_start,
                chunk_end=item.chunk_end,
                locator=dict(item.locator),
                heading=item.heading,
            )
        )
        vectors.append(unpack_vector(item.embedding_blob, item.embedding_dim))

    if not vectors:
        return [], np.zeros((0, index.embedding_dim or 1), dtype=np.float32)
    return chunks, np.vstack(vectors).astype(np.float32, copy=False)


def _compute_dense_scores(
    db: Session,
    *,
    workspace_id: UUID,
    user_id: UUID,
    query: str,
    chunks: list[RetrievalChunk],
    matrix: np.ndarray | None,
    provider: EmbeddingProvider,
    model: str,
    settings: Settings,
) -> dict[str, float] | None:
    if not chunks:
        return {}
    if matrix is not None and matrix.size > 0:
        if provider is EmbeddingProvider.LOCAL_TFIDF:
            q_vec = embed_local_tfidf([query], corpus_texts=[c.text for c in chunks])[0]
        else:
            base_url, api_key = _resolve_embedding_connection(
                db, workspace_id, user_id, provider, settings
            )
            q_vec = embed_texts(provider, model, [query], base_url=base_url, api_key=api_key)[0]
        sims = cosine_scores(q_vec, matrix)
        return {
            chunk.chunk_id: float(sims[i]) for i, chunk in enumerate(chunks) if float(sims[i]) > 0.0
        }
    # Live offline fallback: local TF-IDF dense vector scoring without network calls.
    texts = [chunk.text for chunk in chunks]
    doc_vecs = embed_local_tfidf(texts, corpus_texts=texts)
    q_vec = embed_local_tfidf([query], corpus_texts=texts)[0]
    doc_matrix = np.vstack(doc_vecs).astype(np.float32, copy=False)
    sims = cosine_scores(q_vec, doc_matrix)
    return {
        chunk.chunk_id: float(sims[i]) for i, chunk in enumerate(chunks) if float(sims[i]) > 0.0
    }


def _advice_public(advice: RetrievalAdvice) -> RetrievalAdvicePublic:
    return RetrievalAdvicePublic(
        intent=advice.intent,
        recommended_strategy=advice.recommended_strategy,
        reason=advice.reason,
        alternatives=list(advice.alternatives),
        index_fields=list(advice.index_fields),
    )


def get_advice(question: str) -> RetrievalAdvicePublic:
    return _advice_public(advise(question))


def list_indexed_chunks(
    db: Session,
    *,
    workspace_id: UUID,
    storage_root: Path,
    settings: Settings,
    limit: int = 50,
) -> list[IndexedChunkSummary]:
    config = get_or_create_rag_config(db, workspace_id)
    tables = _active_tables(db, workspace_id)
    collection_version = _collection_version(tables)
    index = _latest_matching_index(
        db,
        workspace_id=workspace_id,
        collection_version=collection_version,
        embedding_provider=config.embedding_provider,
        embedding_model=config.embedding_model,
        chunking_strategy=config.chunking_strategy,
    )
    if index is not None:
        chunks, _ = _hydrate_indexed_chunks(
            db, index=index, tables=tables, storage_root=storage_root
        )
    else:
        chunks = build_chunks(
            tables,
            storage_root=storage_root,
            settings=settings,
            chunking_config=ChunkingConfig(
                strategy=ChunkingStrategy(config.chunking_strategy),
                chunk_size=config.chunk_size,
                chunk_overlap=config.chunk_overlap,
                delimiter=config.delimiter,
                section_pattern=config.section_pattern,
            ),
        )
    return [
        IndexedChunkSummary(
            chunk_id=item.chunk_id,
            dataset_name=item.dataset_name,
            table_name=item.table_name,
            source_version=item.version,
            row_number=item.row_number + 1,
            column_name=item.column_name,
            heading=item.heading,
            locator=item.locator,
            token_count=estimate_tokens(item.text),
            excerpt=item.text[:300],
        )
        for item in chunks[:limit]
    ]


def search(
    db: Session,
    *,
    workspace_id: UUID,
    query: str,
    strategy: RetrievalStrategy | str,
    top_k: int | None,
    storage_root: Path,
    settings: Settings,
    dataset_name: str | None = None,
    user_id: UUID | None = None,
    min_confidence: float | None = None,
    rrf_k: int | None = None,
    per_index_k: int | None = None,
    semantic_weight: float | None = None,
    lexical_weight: float | None = None,
    chunking_strategy: ChunkingStrategy | None = None,
    chunk_size: int | None = None,
    chunk_overlap: int | None = None,
    delimiter: str | None = None,
    section_pattern: str | None = None,
    rerank_enabled: bool | None = None,
    use_index: bool = True,
    agent_id: UUID | None = None,
    embedding_provider: EmbeddingProvider | None = None,
    embedding_model: str | None = None,
    selected_datasets: list[str] | None = None,
) -> RetrievalSearchResponse:
    started = time.perf_counter()
    if len(query.strip()) == 0:
        raise PlanValidationError("Retrieval query must not be blank")
    if len(query) > settings.retrieval_max_query_chars:
        raise PlanLimitError(
            f"Retrieval query exceeds {settings.retrieval_max_query_chars} characters"
        )

    config = get_or_create_rag_config(db, workspace_id)
    effective_top_k = top_k if top_k is not None else config.top_k
    if effective_top_k > settings.retrieval_max_top_k:
        raise PlanLimitError(f"top_k exceeds {settings.retrieval_max_top_k}")
    effective_min_conf = min_confidence if min_confidence is not None else config.min_confidence
    effective_rrf_k = rrf_k if rrf_k is not None else config.rrf_k
    effective_per_index_k = per_index_k if per_index_k is not None else config.per_index_k
    effective_sem_w = semantic_weight if semantic_weight is not None else config.semantic_weight
    effective_lex_w = lexical_weight if lexical_weight is not None else config.lexical_weight
    effective_rerank = rerank_enabled if rerank_enabled is not None else config.rerank_enabled
    effective_chunk_strategy = chunking_strategy or ChunkingStrategy(config.chunking_strategy)
    effective_chunk_size = chunk_size if chunk_size is not None else config.chunk_size
    effective_chunk_overlap = chunk_overlap if chunk_overlap is not None else config.chunk_overlap
    effective_delimiter = delimiter if delimiter is not None else config.delimiter
    effective_section_pattern = (
        section_pattern if section_pattern is not None else config.section_pattern
    )
    if effective_chunk_overlap >= effective_chunk_size:
        raise PlanValidationError("chunk_overlap must be smaller than chunk_size")
    _validate_section_pattern(effective_section_pattern)

    tables = _active_tables(db, workspace_id)
    collection_version = _collection_version(tables)
    advice = advise(query)
    if strategy == "auto":
        if advice.recommended_strategy is None:
            raise PlanValidationError(
                "This is a numerical question; use the analytics endpoint instead of retrieval"
            )
        selected_strategy = advice.recommended_strategy
    else:
        selected_strategy = RetrievalStrategy(strategy)

    embed_provider = embedding_provider or EmbeddingProvider(config.embedding_provider)
    embed_model = embedding_model or config.embedding_model
    used_vector_index = False
    index_id: UUID | None = None
    matrix: np.ndarray | None = None
    chunks: list[RetrievalChunk]

    # When querying a specific RAG deployment, check its own dedicated collection fingerprint.
    if selected_datasets:
        allowed_names = {n.casefold() for n in selected_datasets}
        scoped_tables = [t for t in tables if t.version.dataset.name.casefold() in allowed_names]
    elif dataset_name is not None:
        scoped_tables = [
            t for t in tables if t.version.dataset.name.casefold() == dataset_name.casefold()
        ]
    else:
        scoped_tables = tables
    index_collection_ver = _collection_version(scoped_tables)

    # Only use the persisted vector index when caller didn't override chunking inline.
    inline_chunk_override = any(
        val is not None
        for val in (chunking_strategy, chunk_size, chunk_overlap, delimiter, section_pattern)
    )
    matching_index = (
        _latest_matching_index(
            db,
            workspace_id=workspace_id,
            collection_version=index_collection_ver,
            embedding_provider=embed_provider.value,
            embedding_model=embed_model,
            chunking_strategy=effective_chunk_strategy.value,
            agent_id=agent_id,
        )
        if use_index and (agent_id is not None or not inline_chunk_override)
        else None
    )
    if matching_index is not None:
        chunks, matrix = _hydrate_indexed_chunks(
            db,
            index=matching_index,
            tables=scoped_tables,
            storage_root=storage_root,
            dataset_name=dataset_name,
        )
        used_vector_index = True
        index_id = matching_index.id
    else:
        chunk_cfg = ChunkingConfig(
            strategy=effective_chunk_strategy,
            chunk_size=effective_chunk_size,
            chunk_overlap=effective_chunk_overlap,
            delimiter=effective_delimiter,
            section_pattern=effective_section_pattern,
        )
        chunks = build_chunks(
            scoped_tables,
            storage_root=storage_root,
            settings=settings,
            dataset_name=dataset_name,
            chunking_config=chunk_cfg,
        )

    dense_scores: dict[str, float] | None = None
    needs_dense = selected_strategy in {
        RetrievalStrategy.SEMANTIC,
        RetrievalStrategy.HYBRID,
        RetrievalStrategy.RERANK,
    }
    if needs_dense and chunks:
        active_provider = embed_provider if used_vector_index else EmbeddingProvider.LOCAL_TFIDF
        active_model = embed_model if used_vector_index else "tfidf-hash-v1"
        if user_id is not None or active_provider is EmbeddingProvider.LOCAL_TFIDF:
            try:
                dense_scores = _compute_dense_scores(
                    db,
                    workspace_id=workspace_id,
                    user_id=user_id or UUID(int=0),
                    query=query,
                    chunks=chunks,
                    matrix=matrix if used_vector_index else None,
                    provider=active_provider,
                    model=active_model,
                    settings=settings,
                )
            except EmbeddingError:
                # Fall back to local dense scoring rather than failing search completely.
                dense_scores = None
                used_vector_index = False
                index_id = None
        else:
            dense_scores = None

    unfiltered = search_chunks(
        query,
        chunks,
        strategy=selected_strategy,
        top_k=effective_top_k,
        rrf_k=effective_rrf_k,
        per_index_k=effective_per_index_k,
        min_confidence=0.0,
        semantic_weight=effective_sem_w,
        lexical_weight=effective_lex_w,
        dense_scores=dense_scores,
        rerank_enabled=effective_rerank,
    )
    ranked = [item for item in unfiltered if item.confidence >= effective_min_conf]
    filtered_out_count = len(unfiltered) - len(ranked)

    query_hash = hashlib.sha256(query.encode()).hexdigest()
    citations: list[RetrievalCitationPublic] = []
    for rank, item in enumerate(ranked, start=1):
        chunk = item.chunk
        citation = RetrievalCitation(
            id=uuid4(),
            workspace_id=workspace_id,
            table_id=UUID(chunk.table_id),
            row_number=chunk.row_number,
            column_name=chunk.column_name,
            chunk_start=chunk.chunk_start,
            chunk_end=chunk.chunk_end,
            query_hash=query_hash,
        )
        db.add(citation)
        citations.append(
            RetrievalCitationPublic(
                citation_id=citation.id,
                rank=rank,
                score=round(item.score, 8),
                confidence=round(item.confidence, 6),
                lexical_score=item.lexical_score,
                semantic_score=item.semantic_score,
                lexical_rank=item.lexical_rank,
                semantic_rank=item.semantic_rank,
                dataset_name=chunk.dataset_name,
                table_name=chunk.table_name,
                source_version=chunk.version,
                column_name=chunk.column_name,
                row_number=chunk.row_number + 1,
                locator=chunk.locator,
                heading=chunk.heading,
                chunk_id=chunk.chunk_id,
                excerpt=chunk.text,
                coverage="complete" if chunk.chunk_start == 0 else "partial",
            )
        )
    db.commit()
    return RetrievalSearchResponse(
        query=query,
        strategy=selected_strategy,
        advisor=_advice_public(advice),
        collection_version=collection_version,
        total_chunks=len(chunks),
        citations=citations,
        index_id=index_id,
        embedding_provider=embed_provider.value if used_vector_index else "local_tfidf",
        embedding_model=embed_model if used_vector_index else "tfidf-hash-v1",
        chunking_strategy=effective_chunk_strategy,
        min_confidence=effective_min_conf,
        rrf_k=effective_rrf_k,
        filtered_out_count=filtered_out_count,
        used_vector_index=used_vector_index,
        duration_ms=round((time.perf_counter() - started) * 1000.0, 2),
    )


def run_workspace_benchmark(
    db: Session,
    *,
    workspace_id: UUID,
    user_id: UUID,
    storage_root: Path,
    settings: Settings,
    request: BenchmarkRunRequest,
) -> EvaluationRun:
    config = get_or_create_rag_config(db, workspace_id)
    tables = _active_tables(db, workspace_id)
    collection_version = _collection_version(tables)
    embed_provider = EmbeddingProvider(config.embedding_provider)
    matching_index = (
        _latest_matching_index(
            db,
            workspace_id=workspace_id,
            collection_version=collection_version,
            embedding_provider=embed_provider.value,
            embedding_model=config.embedding_model,
            chunking_strategy=config.chunking_strategy,
        )
        if request.use_index
        else None
    )
    matrix: np.ndarray | None = None
    if matching_index is not None:
        chunks, matrix = _hydrate_indexed_chunks(
            db, index=matching_index, tables=tables, storage_root=storage_root
        )
    else:
        chunks = build_chunks(
            tables,
            storage_root=storage_root,
            settings=settings,
            chunking_config=ChunkingConfig(
                strategy=ChunkingStrategy(config.chunking_strategy),
                chunk_size=config.chunk_size,
                chunk_overlap=config.chunk_overlap,
                delimiter=config.delimiter,
                section_pattern=config.section_pattern,
            ),
        )
    if not chunks:
        raise PlanValidationError("No indexable text chunks exist in this workspace yet")

    query_dense_scores: dict[str, dict[str, float]] = {}
    for case in request.cases:
        if case.query in query_dense_scores:
            continue
        scores = _compute_dense_scores(
            db,
            workspace_id=workspace_id,
            user_id=user_id,
            query=case.query,
            chunks=chunks,
            matrix=matrix,
            provider=embed_provider
            if matching_index is not None
            else EmbeddingProvider.LOCAL_TFIDF,
            model=config.embedding_model if matching_index is not None else "tfidf-hash-v1",
            settings=settings,
        )
        if scores is not None:
            query_dense_scores[case.query] = scores

    cases = [
        BenchmarkCase(query=item.query, relevant_chunk_ids=frozenset(item.relevant_chunk_ids))
        for item in request.cases
    ]
    report = run_benchmark(
        chunks,
        cases,
        top_k=request.top_k,
        rrf_k=request.rrf_k,
        per_index_k=request.per_index_k,
        min_confidence=request.min_confidence,
        semantic_weight=request.semantic_weight,
        lexical_weight=request.lexical_weight,
        query_dense_scores=query_dense_scores,
    )
    run = EvaluationRun(
        workspace_id=workspace_id,
        name=request.name,
        collection_version=collection_version,
        top_k=request.top_k,
        case_count=len(cases),
        config={
            "embedding_provider": config.embedding_provider if matching_index else "local_tfidf",
            "embedding_model": config.embedding_model if matching_index else "tfidf-hash-v1",
            "chunking_strategy": config.chunking_strategy,
            "rrf_k": request.rrf_k,
            "per_index_k": request.per_index_k,
            "min_confidence": request.min_confidence,
            "semantic_weight": request.semantic_weight,
            "lexical_weight": request.lexical_weight,
            "used_vector_index": matching_index is not None,
        },
        results=report,
        created_by_id=user_id,
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    return run


def list_evaluation_runs(db: Session, workspace_id: UUID, limit: int = 20) -> list[EvaluationRun]:
    return list(
        db.scalars(
            select(EvaluationRun)
            .where(EvaluationRun.workspace_id == workspace_id)
            .order_by(EvaluationRun.created_at.desc())
            .limit(limit)
        )
    )


def view_citation(
    db: Session,
    *,
    workspace_id: UUID,
    citation_id: UUID,
    storage_root: Path,
) -> CitationViewPublic:
    citation = db.scalar(
        select(RetrievalCitation)
        .where(
            RetrievalCitation.id == citation_id,
            RetrievalCitation.workspace_id == workspace_id,
        )
        .options(
            joinedload(RetrievalCitation.table)
            .joinedload(DatasetTable.version)
            .joinedload(DatasetVersion.dataset),
            joinedload(RetrievalCitation.table).selectinload(DatasetTable.columns),
        )
    )
    if citation is None:
        raise AnalyticsTargetNotFound("Citation not found")
    table = citation.table
    column = next((item for item in table.columns if item.name == citation.column_name), None)
    if column is None:
        raise AnalyticsTargetNotFound("Citation source column not found")
    path = resolve_storage_path(storage_root, table.parquet_path)
    try:
        rows = pq.read_table(str(path), columns=[citation.column_name]).to_pylist()
    except (OSError, ValueError, RuntimeError) as exc:
        raise AnalyticsTargetNotFound("Citation source is no longer available") from exc
    if not 0 <= citation.row_number < len(rows):
        raise AnalyticsTargetNotFound("Citation source row is no longer available")
    value = rows[citation.row_number].get(citation.column_name)
    if not isinstance(value, str):
        raise AnalyticsTargetNotFound("Citation source is not textual")
    redacted = column.sensitivity is Sensitivity.SENSITIVE
    excerpt = "***" if redacted else value[citation.chunk_start : citation.chunk_end]
    locator: dict[str, str | int] = {"row": citation.row_number + 1}
    if "page_number" in {item.name for item in table.columns}:
        page_rows = pq.read_table(str(path), columns=["page_number"]).to_pylist()
        page = page_rows[citation.row_number].get("page_number")
        if isinstance(page, int):
            locator["page"] = page
    return CitationViewPublic(
        citation_id=citation.id,
        dataset_name=table.version.dataset.name,
        table_name=table.name,
        source_version=table.version.version,
        column_name=citation.column_name,
        row_number=citation.row_number + 1,
        locator=locator,
        excerpt=excerpt,
        redacted=redacted,
        metadata={
            "sensitivity": column.sensitivity.value,
            "sensitivity_reason": column.sensitivity_reason,
            "source_fingerprint": table.version.fingerprint,
        },
    )
