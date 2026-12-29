"""Dataset registry endpoints.

Phase 01 registers dataset metadata only (name, description, status, version).
File upload, parsing, versioning and profiling arrive in Phase 02. Every query
is scoped by ``workspace_id`` so datasets can never leak across workspaces.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from mindweave.backend.auth.dependencies import AppSettings, DbSession
from mindweave.backend.models import Dataset
from mindweave.backend.schemas.datasets import DatasetCreate, DatasetPublic, DatasetUpdate
from mindweave.ingestion.storage import remove_dataset_storage
from mindweave.security.access import Permission, WorkspaceAccess, require_permission

router = APIRouter(prefix="/workspaces/{workspace_id}/datasets", tags=["datasets"])

CanReadDatasets = Annotated[WorkspaceAccess, Depends(require_permission(Permission.DATASETS_READ))]
CanWriteDatasets = Annotated[
    WorkspaceAccess, Depends(require_permission(Permission.DATASETS_WRITE))
]
CanDeleteDatasets = Annotated[
    WorkspaceAccess, Depends(require_permission(Permission.DATASETS_DELETE))
]

_DUPLICATE_NAME_DETAIL = "A dataset with this name already exists in this workspace"


def _get_dataset_or_404(db: Session, workspace_id: UUID, dataset_id: UUID) -> Dataset:
    dataset = db.scalar(
        select(Dataset).where(Dataset.id == dataset_id, Dataset.workspace_id == workspace_id)
    )
    if dataset is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dataset not found")
    return dataset


def _ensure_name_available(
    db: Session, workspace_id: UUID, name: str, *, exclude_id: UUID | None = None
) -> None:
    stmt = select(Dataset.id).where(
        Dataset.workspace_id == workspace_id,
        func.lower(Dataset.name) == name.lower(),
    )
    if exclude_id is not None:
        stmt = stmt.where(Dataset.id != exclude_id)
    if db.scalar(stmt) is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_DUPLICATE_NAME_DETAIL)


@router.post("", response_model=DatasetPublic, status_code=status.HTTP_201_CREATED)
def create_dataset(payload: DatasetCreate, access: CanWriteDatasets, db: DbSession) -> Dataset:
    _ensure_name_available(db, access.workspace.id, payload.name)
    dataset = Dataset(
        workspace_id=access.workspace.id,
        name=payload.name,
        description=payload.description,
        created_by_id=access.user.id,
    )
    db.add(dataset)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=_DUPLICATE_NAME_DETAIL
        ) from exc
    db.refresh(dataset)
    return dataset


@router.get("", response_model=list[DatasetPublic])
def list_datasets(access: CanReadDatasets, db: DbSession) -> Sequence[Dataset]:
    return db.scalars(
        select(Dataset)
        .where(Dataset.workspace_id == access.workspace.id)
        .order_by(func.lower(Dataset.name), Dataset.id)
    ).all()


@router.get("/{dataset_id}", response_model=DatasetPublic)
def get_dataset(dataset_id: UUID, access: CanReadDatasets, db: DbSession) -> Dataset:
    return _get_dataset_or_404(db, access.workspace.id, dataset_id)


@router.patch("/{dataset_id}", response_model=DatasetPublic)
def update_dataset(
    dataset_id: UUID, payload: DatasetUpdate, access: CanWriteDatasets, db: DbSession
) -> Dataset:
    dataset = _get_dataset_or_404(db, access.workspace.id, dataset_id)
    provided = payload.model_fields_set

    if "name" in provided and payload.name is not None:
        if payload.name.lower() != dataset.name.lower():
            _ensure_name_available(db, access.workspace.id, payload.name, exclude_id=dataset.id)
        dataset.name = payload.name
    if "description" in provided:
        dataset.description = payload.description

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=_DUPLICATE_NAME_DETAIL
        ) from exc
    db.refresh(dataset)
    return dataset


@router.delete("/{dataset_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_dataset(
    dataset_id: UUID, access: CanDeleteDatasets, db: DbSession, settings: AppSettings
) -> Response:
    dataset = _get_dataset_or_404(db, access.workspace.id, dataset_id)
    db.delete(dataset)
    db.commit()
    # Versions, tables and columns are removed by ON DELETE CASCADE; clear artefacts too.
    remove_dataset_storage(settings.storage_dir, access.workspace.id, dataset_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
