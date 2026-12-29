"""Local filesystem storage layout for uploads and derived artefacts.

Phase 02 keeps original bytes and Parquet partitions under a local storage root
(``MINDWEAVE_STORAGE_DIR``, default ``var/storage``). Paths are derived only
from server-generated identifiers and sanitised table names, and resolved paths
are checked to stay inside the storage root. An object-store backend (MinIO or
Azure Blob) can replace this module later without changing the API.
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path
from uuid import UUID


def _dataset_prefix(kind: str, workspace_id: UUID, dataset_id: UUID, version: int) -> str:
    return f"{kind}/{workspace_id}/{dataset_id}/v{version}"


def upload_relative_path(workspace_id: UUID, dataset_id: UUID, version: int, suffix: str) -> str:
    return f"{_dataset_prefix('uploads', workspace_id, dataset_id, version)}/original{suffix}"


def table_file_stem(ordinal: int, table_name: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9_-]+", "_", table_name).strip("_")[:60] or "table"
    return f"{ordinal:02d}_{slug}"


def parquet_relative_path(
    workspace_id: UUID, dataset_id: UUID, version: int, ordinal: int, table_name: str
) -> str:
    stem = table_file_stem(ordinal, table_name)
    return f"{_dataset_prefix('parquet', workspace_id, dataset_id, version)}/{stem}.parquet"


def rejected_relative_path(
    workspace_id: UUID, dataset_id: UUID, version: int, ordinal: int, table_name: str
) -> str:
    stem = table_file_stem(ordinal, table_name)
    return f"{_dataset_prefix('rejected', workspace_id, dataset_id, version)}/{stem}.parquet"


def resolve_storage_path(root: Path, relative: str) -> Path:
    """Resolve ``relative`` under ``root``, refusing paths that escape the root."""
    root_resolved = root.resolve()
    target = (root_resolved / relative).resolve()
    if target != root_resolved and not target.is_relative_to(root_resolved):
        msg = "storage path escapes the storage root"
        raise ValueError(msg)
    return target


def remove_dataset_storage(root: Path, workspace_id: UUID, dataset_id: UUID) -> None:
    """Delete every artefact for a dataset (called after the DB rows are removed)."""
    for kind in ("uploads", "parquet", "rejected"):
        directory = root / kind / str(workspace_id) / str(dataset_id)
        if directory.exists():
            shutil.rmtree(directory, ignore_errors=True)


def remove_version_storage(
    root: Path,
    workspace_id: UUID,
    dataset_id: UUID,
    version: int,
    *,
    include_uploads: bool = True,
) -> None:
    """Delete artefacts created for one version that never became usable."""
    kinds = ("uploads", "parquet", "rejected") if include_uploads else ("parquet", "rejected")
    for kind in kinds:
        directory = root / kind / str(workspace_id) / str(dataset_id) / f"v{version}"
        if directory.exists():
            shutil.rmtree(directory, ignore_errors=True)
