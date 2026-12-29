"""Unit tests for local storage path helpers and Parquet writers."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from mindweave.ingestion.parquet import write_rejected_rows_parquet, write_table_parquet
from mindweave.ingestion.profile import build_column
from mindweave.ingestion.storage import (
    parquet_relative_path,
    rejected_relative_path,
    remove_dataset_storage,
    remove_version_storage,
    resolve_storage_path,
    table_file_stem,
    upload_relative_path,
)
from mindweave.ingestion.types import ParsedTable, RejectedRow, TableKind


def test_storage_layout_helpers() -> None:
    workspace_id = uuid4()
    dataset_id = uuid4()

    assert (
        upload_relative_path(workspace_id, dataset_id, 2, ".csv")
        == f"uploads/{workspace_id}/{dataset_id}/v2/original.csv"
    )
    assert (
        parquet_relative_path(workspace_id, dataset_id, 1, 0, "Quarterly Sales!")
        == f"parquet/{workspace_id}/{dataset_id}/v1/00_Quarterly_Sales.parquet"
    )
    assert (
        rejected_relative_path(workspace_id, dataset_id, 1, 3, "!!!")
        == f"rejected/{workspace_id}/{dataset_id}/v1/03_table.parquet"
    )
    assert table_file_stem(2, "x" * 100) == f"02_{'x' * 60}"


def test_resolve_storage_path_blocks_escapes(tmp_path: Path) -> None:
    root = tmp_path / "storage"
    root.mkdir()
    inside = resolve_storage_path(root, "uploads/a/b.parquet")
    assert inside == (root / "uploads/a/b.parquet").resolve()
    for bad in ("../outside.txt", "a/../../outside.txt", "/etc/passwd"):
        with pytest.raises(ValueError, match="escapes"):
            resolve_storage_path(root, bad)


def test_remove_dataset_and_version_storage(tmp_path: Path) -> None:
    root = tmp_path / "storage"
    workspace_id, dataset_id, other_id = uuid4(), uuid4(), uuid4()
    for kind in ("uploads", "parquet", "rejected"):
        for did in (dataset_id, other_id):
            for version in (1, 2):
                target = root / kind / str(workspace_id) / str(did) / f"v{version}"
                target.mkdir(parents=True)
                (target / "file").write_text("x")

    remove_version_storage(root, workspace_id, dataset_id, 1, include_uploads=False)
    dataset_dir = root / "parquet" / str(workspace_id) / str(dataset_id)
    assert not (dataset_dir / "v1").exists()
    assert (dataset_dir / "v2").exists()
    assert (root / "uploads" / str(workspace_id) / str(dataset_id) / "v1").exists()

    remove_dataset_storage(root, workspace_id, dataset_id)
    for kind in ("uploads", "parquet", "rejected"):
        assert not (root / kind / str(workspace_id) / str(dataset_id)).exists()
        assert (root / kind / str(workspace_id) / str(other_id)).exists()


def _sample_table() -> ParsedTable:
    specs: list[tuple[str, list[str]]] = [
        ("id", ["1", "2"]),
        ("amount", ["10.50", "0.25"]),
        ("code", ["001", "002"]),
        ("active", ["true", "false"]),
        ("joined", ["2024-01-02", "2024-01-03"]),
        ("seen", ["2024-01-02T03:04:05", "2024-01-03 04:05:06"]),
        ("category", ["1", "two"]),
    ]
    columns = [
        build_column(name, index, values, parse_strings=True)
        for index, (name, values) in enumerate(specs)
    ]
    return ParsedTable(
        name="Sample",
        kind=TableKind.DATA,
        columns=columns,
        row_count=2,
        rejected_rows=[RejectedRow(3, "formula has no cached value")],
        warnings=["one warning"],
    )


def test_write_table_parquet_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "00_sample.parquet"
    write_table_parquet(_sample_table(), path)

    loaded = pq.read_table(path)
    schema = loaded.schema
    assert schema.field("id").type == pa.int64()
    assert schema.field("amount").type == pa.decimal128(38, 2)
    assert schema.field("code").type == pa.string()
    assert schema.field("active").type == pa.bool_()
    assert schema.field("joined").type == pa.date32()
    assert schema.field("seen").type == pa.timestamp("us")
    assert schema.field("category").type == pa.string()

    assert loaded.column("id").to_pylist() == [1, 2]
    assert loaded.column("amount").to_pylist() == [Decimal("10.50"), Decimal("0.25")]
    assert loaded.column("code").to_pylist() == ["001", "002"]
    assert loaded.column("active").to_pylist() == [True, False]
    assert loaded.column("joined").to_pylist() == [date(2024, 1, 2), date(2024, 1, 3)]
    assert loaded.column("seen").to_pylist() == [
        datetime(2024, 1, 2, 3, 4, 5),
        datetime(2024, 1, 3, 4, 5, 6),
    ]
    assert loaded.column("category").to_pylist() == ["1", "two"]


def test_write_empty_table_parquet(tmp_path: Path) -> None:
    column = build_column("blank", 0, [], parse_strings=True)
    table = ParsedTable(name="Empty", kind=TableKind.DATA, columns=[column], row_count=0)
    path = tmp_path / "empty.parquet"
    write_table_parquet(table, path)
    loaded = pq.read_table(path)
    assert loaded.num_rows == 0
    assert loaded.schema.field("blank").type == pa.string()


def test_write_rejected_rows_parquet(tmp_path: Path) -> None:
    path = tmp_path / "rejected.parquet"
    write_rejected_rows_parquet(
        [RejectedRow(3, "formula has no cached value"), RejectedRow(7, "cell error #REF!")],
        path,
    )
    loaded = pq.read_table(path)
    assert loaded.schema.field("row_number").type == pa.int64()
    assert loaded.schema.field("reason").type == pa.string()
    assert loaded.column("row_number").to_pylist() == [3, 7]
    assert loaded.column("reason").to_pylist() == [
        "formula has no cached value",
        "cell error #REF!",
    ]
