"""Workspace-scoped local retrieval, citation persistence and viewing."""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from pathlib import Path
from uuid import UUID, uuid4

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
    RetrievalCitation,
)
from mindweave.backend.schemas.retrieval import (
    CitationViewPublic,
    RetrievalAdvicePublic,
    RetrievalCitationPublic,
    RetrievalSearchResponse,
)
from mindweave.ingestion.storage import resolve_storage_path
from mindweave.ingestion.types import ColumnType, Sensitivity, TableKind
from mindweave.retrieval.advisor import RetrievalAdvice, advise
from mindweave.retrieval.search import (
    RetrievalChunk,
    RetrievalStrategy,
    search_chunks,
)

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


def _chunk_text(text: str, chunk_chars: int, overlap_chars: int) -> Iterable[tuple[int, int, str]]:
    if not text:
        return
    step = max(1, chunk_chars - min(overlap_chars, chunk_chars - 1))
    start = 0
    while start < len(text):
        end = min(len(text), start + chunk_chars)
        excerpt = text[start:end].strip()
        if excerpt:
            leading = len(text[start:end]) - len(text[start:end].lstrip())
            yield start + leading, end, excerpt
        if end >= len(text):
            break
        start += step


def _collection_version(tables: list[DatasetTable]) -> str:
    value = "|".join(
        f"{table.id}:{table.version.version}:{table.version.fingerprint}" for table in tables
    )
    return hashlib.sha256(value.encode()).hexdigest()[:16]


def build_chunks(
    tables: list[DatasetTable],
    *,
    storage_root: Path,
    settings: Settings,
    dataset_name: str | None = None,
) -> list[RetrievalChunk]:
    """Build a bounded local index from safe text columns in active tables."""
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
                for chunk_index, (start, end, text) in enumerate(
                    _chunk_text(
                        value,
                        settings.retrieval_chunk_chars,
                        settings.retrieval_chunk_overlap_chars,
                    )
                ):
                    chunk_id = f"{table.id}:{row_number}:{column_name}:{chunk_index}"
                    chunks.append(
                        RetrievalChunk(
                            chunk_id=chunk_id,
                            text=text,
                            table_id=str(table.id),
                            dataset_name=table.version.dataset.name,
                            table_name=table.name,
                            version=table.version.version,
                            row_number=row_number,
                            column_name=column_name,
                            chunk_start=start,
                            chunk_end=end,
                            locator=locator,
                        )
                    )
                    if len(chunks) > settings.retrieval_max_chunks:
                        raise PlanLimitError(
                            f"Retrieval index exceeds {settings.retrieval_max_chunks:,} chunks"
                        )
    return chunks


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


def search(
    db: Session,
    *,
    workspace_id: UUID,
    query: str,
    strategy: RetrievalStrategy | str,
    top_k: int,
    storage_root: Path,
    settings: Settings,
    dataset_name: str | None = None,
) -> RetrievalSearchResponse:
    if len(query.strip()) == 0:
        raise PlanValidationError("Retrieval query must not be blank")
    if len(query) > settings.retrieval_max_query_chars:
        raise PlanLimitError(
            f"Retrieval query exceeds {settings.retrieval_max_query_chars} characters"
        )
    if top_k > settings.retrieval_max_top_k:
        raise PlanLimitError(f"top_k exceeds {settings.retrieval_max_top_k}")
    tables = _active_tables(db, workspace_id)
    advice = advise(query)
    if strategy == "auto":
        if advice.recommended_strategy is None:
            raise PlanValidationError(
                "This is a numerical question; use the analytics endpoint instead of retrieval"
            )
        selected_strategy = advice.recommended_strategy
    else:
        selected_strategy = RetrievalStrategy(strategy)
    chunks = build_chunks(
        tables,
        storage_root=storage_root,
        settings=settings,
        dataset_name=dataset_name,
    )
    ranked = search_chunks(query, chunks, strategy=selected_strategy, top_k=top_k)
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
                dataset_name=chunk.dataset_name,
                table_name=chunk.table_name,
                source_version=chunk.version,
                column_name=chunk.column_name,
                row_number=chunk.row_number + 1,
                locator=chunk.locator,
                excerpt=chunk.text,
                coverage="complete" if chunk.chunk_start == 0 else "partial",
            )
        )
    db.commit()
    return RetrievalSearchResponse(
        query=query,
        strategy=selected_strategy,
        advisor=_advice_public(advice),
        collection_version=_collection_version(tables),
        total_chunks=len(chunks),
        citations=citations,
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
