"""Dataset version endpoints: upload, list, profile detail and review."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from fastapi import Path as PathParam
from sqlalchemy import select
from sqlalchemy.orm import Session

from mindweave.backend.auth.dependencies import AppSettings, DbSession
from mindweave.backend.models import Dataset, DatasetStatus, DatasetVersion
from mindweave.backend.schemas.versions import (
    VersionDetail,
    VersionPublic,
    VersionReviewRequest,
)
from mindweave.backend.versions.service import (
    DuplicateVersionError,
    ingest_upload,
    list_versions,
    load_version_detail,
)
from mindweave.ingestion.runner import source_type_for_filename
from mindweave.ingestion.types import (
    EmptyFileError,
    FileTooLargeError,
    UnsupportedFileTypeError,
)
from mindweave.security.access import Permission, WorkspaceAccess, require_permission

router = APIRouter(
    prefix="/workspaces/{workspace_id}/datasets/{dataset_id}/versions",
    tags=["datasets"],
)

CanReadVersions = Annotated[WorkspaceAccess, Depends(require_permission(Permission.DATASETS_READ))]
CanUploadVersions = Annotated[
    WorkspaceAccess, Depends(require_permission(Permission.DATASETS_WRITE))
]
CanReviewVersions = Annotated[
    WorkspaceAccess, Depends(require_permission(Permission.DATASETS_REVIEW))
]


def _get_dataset_or_404(db: Session, workspace_id: UUID, dataset_id: UUID) -> Dataset:
    dataset = db.scalar(
        select(Dataset).where(Dataset.id == dataset_id, Dataset.workspace_id == workspace_id)
    )
    if dataset is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dataset not found")
    return dataset


def _get_version_or_404(db: Session, dataset_id: UUID, version: int) -> DatasetVersion:
    row = load_version_detail(db, dataset_id, version)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Dataset version not found"
        )
    return row


@router.post("", response_model=VersionDetail, status_code=status.HTTP_201_CREATED)
def upload_version(
    dataset_id: UUID,
    file: Annotated[UploadFile, File(description="A .xlsx workbook, .csv file or .pdf document")],
    access: CanUploadVersions,
    db: DbSession,
    settings: AppSettings,
) -> DatasetVersion:
    """Upload a file as the next immutable version and profile it synchronously.

    Parsing problems produce a ``201`` with a failed version (``status: "failed"``
    and an ``error`` message). Files that are empty, oversized, unsupported or
    already registered are rejected before a version is created.
    """
    dataset = _get_dataset_or_404(db, access.workspace.id, dataset_id)
    safe_name = (file.filename or "").replace("\\", "/").rsplit("/", 1)[-1].strip()
    filename = safe_name[:255] or "upload"
    try:
        source_type = source_type_for_filename(filename)
    except UnsupportedFileTypeError as exc:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail=str(exc)
        ) from exc

    try:
        return ingest_upload(
            db=db,
            dataset=dataset,
            uploaded_by_id=access.user.id,
            filename=filename,
            source_type=source_type,
            fileobj=file.file,
            settings=settings,
        )
    except UnsupportedFileTypeError as exc:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail=str(exc)
        ) from exc
    except FileTooLargeError as exc:
        raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail=str(exc)) from exc
    except EmptyFileError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    except DuplicateVersionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.get("", response_model=list[VersionPublic])
def get_versions(
    dataset_id: UUID, access: CanReadVersions, db: DbSession
) -> Sequence[DatasetVersion]:
    _get_dataset_or_404(db, access.workspace.id, dataset_id)
    return list_versions(db, dataset_id)


@router.get("/{version}", response_model=VersionDetail)
def get_version(
    dataset_id: UUID,
    version: Annotated[int, PathParam(ge=1)],
    access: CanReadVersions,
    db: DbSession,
) -> DatasetVersion:
    _get_dataset_or_404(db, access.workspace.id, dataset_id)
    return _get_version_or_404(db, dataset_id, version)


@router.post("/{version}/review", response_model=VersionDetail)
def review_version(
    dataset_id: UUID,
    version: Annotated[int, PathParam(ge=1)],
    payload: VersionReviewRequest,
    access: CanReviewVersions,
    db: DbSession,
) -> DatasetVersion:
    """Record an admin review decision on external processing for a version."""
    dataset = _get_dataset_or_404(db, access.workspace.id, dataset_id)
    row = _get_version_or_404(db, dataset_id, version)
    if row.status not in {DatasetStatus.READY, DatasetStatus.NEEDS_REVIEW}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only processed versions can be reviewed",
        )
    row.external_processing_allowed = payload.external_processing_allowed
    row.reviewed_by_id = access.user.id
    row.reviewed_at = datetime.now(UTC)
    if row.status == DatasetStatus.NEEDS_REVIEW and payload.external_processing_allowed:
        row.status = DatasetStatus.READY
        if dataset.version == row.version:
            dataset.status = DatasetStatus.READY
    db.commit()
    return _get_version_or_404(db, dataset_id, version)
