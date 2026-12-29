"""Ingestion orchestration: store the upload, parse it, persist profiles and Parquet.

A version row is only written after the file has been fully read, validated and
parsed, in a single transaction with its tables and columns. A parse failure is
recorded as a failed version with a safe error message; the raw file is kept as
audit evidence and the previously active version (if any) stays active.
"""

from __future__ import annotations

import hashlib
import logging
import os
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import BinaryIO

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, selectinload

from mindweave.backend.config import Settings
from mindweave.backend.memory.service import invalidate_results_for_dataset
from mindweave.backend.models import (
    Dataset,
    DatasetColumn,
    DatasetStatus,
    DatasetTable,
    DatasetVersion,
)
from mindweave.backend.relationships.service import discover_relationships_safe
from mindweave.ingestion.parquet import write_rejected_rows_parquet, write_table_parquet
from mindweave.ingestion.runner import (
    MEDIA_TYPES,
    parse_file,
    verify_content_signature,
)
from mindweave.ingestion.storage import (
    parquet_relative_path,
    rejected_relative_path,
    remove_version_storage,
    resolve_storage_path,
    upload_relative_path,
)
from mindweave.ingestion.types import (
    EmptyFileError,
    FileTooLargeError,
    IngestError,
    ParseLimits,
    ParseResult,
    SourceType,
)

logger = logging.getLogger(__name__)

_CHUNK_SIZE = 1024 * 1024
_HEAD_BYTES = 16


class DuplicateVersionError(Exception):
    """The exact same file content is already registered for this dataset."""

    def __init__(self, existing_version: int) -> None:
        super().__init__(f"Identical file already uploaded as version {existing_version}")
        self.existing_version = existing_version


def _limits(settings: Settings) -> ParseLimits:
    return ParseLimits(
        max_sheets=settings.max_workbook_sheets,
        max_rows=settings.max_rows_per_table,
        max_columns=settings.max_columns_per_table,
        max_pdf_pages=settings.max_pdf_pages,
    )


def _read_upload_to_temp(
    fileobj: BinaryIO, *, max_bytes: int, storage_root: Path
) -> tuple[Path, int, str, bytes]:
    """Stream the upload to a temp file, enforcing the size limit while hashing."""
    temp_dir = storage_root / "tmp"
    temp_dir.mkdir(parents=True, exist_ok=True)
    temp_path = temp_dir / f"{uuid.uuid4().hex}.upload"
    hasher = hashlib.sha256()
    size = 0
    head = b""
    try:
        with temp_path.open("wb") as handle:
            while True:
                chunk = fileobj.read(_CHUNK_SIZE)
                if not chunk:
                    break
                size += len(chunk)
                if size > max_bytes:
                    raise FileTooLargeError(
                        f"File exceeds the maximum upload size of {max_bytes // (1024 * 1024)} MB"
                    )
                if len(head) < _HEAD_BYTES:
                    head += chunk[: _HEAD_BYTES - len(head)]
                hasher.update(chunk)
                handle.write(chunk)
    except BaseException:
        temp_path.unlink(missing_ok=True)
        raise
    if size == 0:
        temp_path.unlink(missing_ok=True)
        raise EmptyFileError("Uploaded file is empty")
    return temp_path, size, hasher.hexdigest(), head


def load_version_detail(
    db: Session, dataset_id: uuid.UUID, version_number: int
) -> DatasetVersion | None:
    return db.scalar(
        select(DatasetVersion)
        .where(
            DatasetVersion.dataset_id == dataset_id,
            DatasetVersion.version == version_number,
        )
        .options(selectinload(DatasetVersion.tables).selectinload(DatasetTable.columns))
    )


def list_versions(db: Session, dataset_id: uuid.UUID) -> Sequence[DatasetVersion]:
    return db.scalars(
        select(DatasetVersion)
        .where(DatasetVersion.dataset_id == dataset_id)
        .order_by(DatasetVersion.version.desc())
    ).all()


def _record_failure(
    db: Session, dataset: Dataset, version: DatasetVersion, message: str, *, had_active: bool
) -> DatasetVersion:
    version.status = DatasetStatus.FAILED
    version.error = message
    version.completed_at = datetime.now(UTC)
    if not had_active:
        dataset.status = DatasetStatus.FAILED
    db.add(version)
    db.commit()
    loaded = load_version_detail(db, dataset.id, version.version)
    if loaded is None:  # pragma: no cover - just committed
        raise RuntimeError("Failed to reload dataset version")
    return loaded


def _persist_parsed_version(
    db: Session,
    *,
    dataset: Dataset,
    version_number: int,
    source_type: SourceType,
    source_filename: str,
    size_bytes: int,
    fingerprint: str,
    raw_rel: str,
    uploaded_by_id: uuid.UUID,
    result: ParseResult,
    storage_root: Path,
) -> DatasetVersion:
    version = DatasetVersion(
        dataset_id=dataset.id,
        version=version_number,
        status=(DatasetStatus.NEEDS_REVIEW if result.has_needs_review else DatasetStatus.READY),
        source_type=source_type,
        source_filename=source_filename,
        media_type=MEDIA_TYPES[source_type],
        size_bytes=size_bytes,
        fingerprint=fingerprint,
        raw_path=raw_rel,
        row_count=result.row_count,
        table_count=result.table_count,
        page_count=result.page_count,
        rejected_row_count=result.rejected_row_count,
        external_processing_allowed=result.external_processing_allowed,
        uploaded_by_id=uploaded_by_id,
        completed_at=datetime.now(UTC),
    )
    db.add(version)
    db.flush()  # assign version.id

    for ordinal, table in enumerate(result.tables):
        parquet_rel = parquet_relative_path(
            dataset.workspace_id, dataset.id, version_number, ordinal, table.name
        )
        write_table_parquet(table, resolve_storage_path(storage_root, parquet_rel))
        rejected_rel: str | None = None
        if table.rejected_rows:
            rejected_rel = rejected_relative_path(
                dataset.workspace_id, dataset.id, version_number, ordinal, table.name
            )
            write_rejected_rows_parquet(
                table.rejected_rows, resolve_storage_path(storage_root, rejected_rel)
            )
        table_row = DatasetTable(
            version_id=version.id,
            ordinal=ordinal,
            name=table.name,
            kind=table.kind,
            row_count=table.row_count,
            column_count=len(table.columns),
            rejected_row_count=len(table.rejected_rows),
            parquet_path=parquet_rel,
            rejected_path=rejected_rel,
            warnings=list(table.warnings),
        )
        table_row.columns = [
            DatasetColumn(
                ordinal=column.ordinal,
                name=column.name,
                inferred_type=column.inferred_type,
                nullable=column.nullable,
                null_count=column.null_count,
                null_rate=(column.null_count / table.row_count if table.row_count else 0.0),
                distinct_count=column.distinct_count,
                is_candidate_key=column.is_candidate_key,
                role=column.role,
                allowed_aggregations=list(column.allowed_aggregations),
                stats=dict(column.stats),
                sensitivity=column.sensitivity,
                sensitivity_reason=column.sensitivity_reason,
            )
            for column in table.columns
        ]
        db.add(table_row)

    # Supersede any previously active version; history stays queryable as retired.
    db.execute(
        update(DatasetVersion)
        .where(
            DatasetVersion.dataset_id == dataset.id,
            DatasetVersion.id != version.id,
            DatasetVersion.status.in_([DatasetStatus.READY, DatasetStatus.NEEDS_REVIEW]),
        )
        .values(status=DatasetStatus.RETIRED)
    )
    dataset.version = version_number
    dataset.status = version.status
    db.commit()
    return version


def ingest_upload(
    *,
    db: Session,
    dataset: Dataset,
    uploaded_by_id: uuid.UUID,
    filename: str,
    source_type: SourceType,
    fileobj: BinaryIO,
    settings: Settings,
) -> DatasetVersion:
    """Validate, store, parse and profile one uploaded file as the next version."""
    storage_root = settings.storage_dir
    limits = _limits(settings)
    raw_abs: Path | None = None
    version_number: int | None = None
    temp_path: Path | None = None
    try:
        temp_path, size_bytes, fingerprint, head = _read_upload_to_temp(
            fileobj, max_bytes=settings.max_upload_bytes, storage_root=storage_root
        )
        verify_content_signature(source_type, head)

        duplicate = db.scalar(
            select(DatasetVersion).where(
                DatasetVersion.dataset_id == dataset.id,
                DatasetVersion.fingerprint == fingerprint,
            )
        )
        if duplicate is not None:
            raise DuplicateVersionError(duplicate.version)

        highest = db.scalar(
            select(func.max(DatasetVersion.version)).where(DatasetVersion.dataset_id == dataset.id)
        )
        version_number = int(highest or 0) + 1
        raw_rel = upload_relative_path(
            dataset.workspace_id, dataset.id, version_number, f".{source_type.value}"
        )
        raw_abs = resolve_storage_path(storage_root, raw_rel)
        raw_abs.parent.mkdir(parents=True, exist_ok=True)
        os.replace(temp_path, raw_abs)
        temp_path = None

        had_active = (
            db.scalar(
                select(DatasetVersion.id)
                .where(
                    DatasetVersion.dataset_id == dataset.id,
                    DatasetVersion.status.in_([DatasetStatus.READY, DatasetStatus.NEEDS_REVIEW]),
                )
                .limit(1)
            )
            is not None
        )

        try:
            result = parse_file(
                source_type,
                raw_abs,
                table_name=Path(filename).stem or "data",
                limits=limits,
            )
        except IngestError as exc:
            assert version_number is not None
            failure = DatasetVersion(
                dataset_id=dataset.id,
                version=version_number,
                source_type=source_type,
                source_filename=filename,
                media_type=MEDIA_TYPES[source_type],
                size_bytes=size_bytes,
                fingerprint=fingerprint,
                raw_path=raw_rel,
                uploaded_by_id=uploaded_by_id,
                table_count=0,
                rejected_row_count=0,
                external_processing_allowed=False,
            )
            return _record_failure(
                db, dataset, failure, str(exc) or "Ingestion failed", had_active=had_active
            )
        except Exception:
            logger.exception(
                "Unexpected ingestion error for dataset %s version %s",
                dataset.id,
                version_number,
            )
            failure = DatasetVersion(
                dataset_id=dataset.id,
                version=version_number,
                source_type=source_type,
                source_filename=filename,
                media_type=MEDIA_TYPES[source_type],
                size_bytes=size_bytes,
                fingerprint=fingerprint,
                raw_path=raw_rel,
                uploaded_by_id=uploaded_by_id,
                table_count=0,
                rejected_row_count=0,
                external_processing_allowed=False,
            )
            return _record_failure(
                db,
                dataset,
                failure,
                "Ingestion failed due to an unexpected error",
                had_active=had_active,
            )

        try:
            _persist_parsed_version(
                db,
                dataset=dataset,
                version_number=version_number,
                source_type=source_type,
                source_filename=filename,
                size_bytes=size_bytes,
                fingerprint=fingerprint,
                raw_rel=raw_rel,
                uploaded_by_id=uploaded_by_id,
                result=result,
                storage_root=storage_root,
            )
        except Exception:
            logger.exception(
                "Failed to persist parsed version %s for dataset %s",
                version_number,
                dataset.id,
            )
            db.rollback()
            remove_version_storage(
                storage_root,
                dataset.workspace_id,
                dataset.id,
                version_number,
                include_uploads=False,
            )
            db.refresh(dataset)
            failure = DatasetVersion(
                dataset_id=dataset.id,
                version=version_number,
                source_type=source_type,
                source_filename=filename,
                media_type=MEDIA_TYPES[source_type],
                size_bytes=size_bytes,
                fingerprint=fingerprint,
                raw_path=raw_rel,
                uploaded_by_id=uploaded_by_id,
                table_count=0,
                rejected_row_count=0,
                external_processing_allowed=False,
            )
            return _record_failure(
                db,
                dataset,
                failure,
                "Ingestion failed while persisting parsed data",
                had_active=had_active,
            )

        # The new version is active; propose joins against the other active tables.
        # Discovery failures are logged and never fail an otherwise valid upload.
        discover_relationships_safe(
            db, workspace_id=dataset.workspace_id, storage_root=storage_root
        )
        try:
            invalidate_results_for_dataset(db, dataset.id, version_number)
        except Exception:
            logger.exception("Result-reference invalidation failed after upload")
        loaded = load_version_detail(db, dataset.id, version_number)
        if loaded is None:  # pragma: no cover - just committed
            raise RuntimeError("Failed to reload dataset version")
        return loaded
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
