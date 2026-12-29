"""Leakage-checked baseline prediction endpoint (Phase 11)."""

from __future__ import annotations

from typing import Annotated, Any, Literal

import pandas as pd
import pyarrow.parquet as pq
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import select
from sqlalchemy.orm import joinedload, selectinload

from mindweave.backend.analytics.service import _active_tables
from mindweave.backend.auth.dependencies import AppSettings, DbSession
from mindweave.backend.models import DatasetTable, DatasetVersion
from mindweave.backend.security.service import record_event
from mindweave.ingestion.storage import resolve_storage_path
from mindweave.ingestion.types import Sensitivity
from mindweave.ml.baseline import BaselineMLError, train_baseline
from mindweave.security.access import Permission, WorkspaceAccess, require_permission

router = APIRouter(prefix="/workspaces/{workspace_id}/ml", tags=["ml"])
CanReadML = Annotated[WorkspaceAccess, Depends(require_permission(Permission.DATASETS_READ))]


class BaselinePredictRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset: Annotated[str, StringConstraints(min_length=1, max_length=120)]
    source: Annotated[str, StringConstraints(min_length=1, max_length=120)]
    target: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    features: list[Annotated[str, StringConstraints(min_length=1, max_length=200)]] = Field(
        min_length=1, max_length=30
    )
    task: Literal["auto", "regression", "classification"] = "auto"
    test_fraction: float = Field(default=0.2, ge=0.05, le=0.5)


class BaselinePredictResponse(BaseModel):
    dataset: str
    source: str
    source_version: int
    task: str
    target: str
    features: list[str]
    train_rows: int
    test_rows: int
    split_mode: str
    metrics: dict[str, float]
    coefficients: dict[str, float]
    intercept: float
    sample_predictions: list[dict[str, Any]]


@router.post("/predict-baseline", response_model=BaselinePredictResponse)
def predict_baseline(
    request: BaselinePredictRequest,
    access: CanReadML,
    db: DbSession,
    settings: AppSettings,
) -> BaselinePredictResponse:
    """Train and evaluate a leakage-checked linear or logistic regression baseline."""
    active_ids = [t.id for t in _active_tables(db, access.workspace.id)]
    table = db.scalar(
        select(DatasetTable)
        .join(DatasetVersion, DatasetTable.version_id == DatasetVersion.id)
        .where(DatasetTable.id.in_(active_ids), DatasetTable.name == request.source)
        .options(
            joinedload(DatasetTable.version).joinedload(DatasetVersion.dataset),
            selectinload(DatasetTable.columns),
        )
    )
    if table is None or table.version.dataset.name.casefold() != request.dataset.casefold():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Active table '{request.dataset}.{request.source}' not found",
        )
    sensitive_cols = {col.name for col in table.columns if col.sensitivity is Sensitivity.SENSITIVE}
    blocked = [c for c in [*request.features, request.target] if c in sensitive_cols]
    if blocked:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Sensitive column(s) cannot be used in ML training: {', '.join(blocked)}",
        )
    path = resolve_storage_path(settings.storage_dir, table.parquet_path)
    cols = list(dict.fromkeys([*request.features, request.target]))
    try:
        frame = pd.DataFrame(pq.read_table(str(path), columns=cols).to_pylist())
        result = train_baseline(
            frame,
            target=request.target,
            features=request.features,
            task=request.task,
            test_fraction=request.test_fraction,
        )
    except (OSError, ValueError, RuntimeError, BaselineMLError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc

    record_event(
        db,
        workspace_id=access.workspace.id,
        user_id=access.user.id,
        event_type="ml.baseline_trained",
        outcome="allowed",
        metadata={
            "dataset": request.dataset,
            "source": request.source,
            "task": result.task,
            "target": result.target,
        },
    )
    return BaselinePredictResponse(
        dataset=table.version.dataset.name,
        source=table.name,
        source_version=table.version.version,
        task=result.task,
        target=result.target,
        features=result.features,
        train_rows=result.train_rows,
        test_rows=result.test_rows,
        split_mode=result.split_mode,
        metrics=result.metrics,
        coefficients=result.coefficients,
        intercept=result.intercept,
        sample_predictions=result.sample_predictions,
    )
