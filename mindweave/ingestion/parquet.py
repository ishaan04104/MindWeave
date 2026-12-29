"""Write typed Parquet partitions for parsed tables and rejected rows."""

from __future__ import annotations

from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from mindweave.ingestion.profile import decimal_scale
from mindweave.ingestion.types import ColumnType, ParsedColumn, ParsedTable, RejectedRow

_DECIMAL_PRECISION = 38


def arrow_type_for(column: ParsedColumn) -> pa.DataType:
    inferred = column.inferred_type
    if inferred == ColumnType.INTEGER:
        return pa.int64()
    if inferred == ColumnType.DECIMAL:
        return pa.decimal128(_DECIMAL_PRECISION, decimal_scale(column.values))
    if inferred == ColumnType.BOOLEAN:
        return pa.bool_()
    if inferred == ColumnType.DATE:
        return pa.date32()
    if inferred == ColumnType.DATETIME:
        return pa.timestamp("us")
    # STRING, MIXED and EMPTY are stored as nullable UTF-8 text.
    return pa.string()


def write_table_parquet(table: ParsedTable, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    arrays = {
        column.name: pa.array(column.values, type=arrow_type_for(column))
        for column in table.columns
    }
    pq.write_table(pa.table(arrays), str(path), compression="snappy")


def write_rejected_rows_parquet(rows: list[RejectedRow], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    table = pa.table(
        {
            "row_number": pa.array([row.row_number for row in rows], type=pa.int64()),
            "reason": pa.array([row.reason for row in rows], type=pa.string()),
        }
    )
    pq.write_table(table, str(path), compression="snappy")
