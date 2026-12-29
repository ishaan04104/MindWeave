"""Phase 02 exit condition: parse a workbook and a PDF, record lineage, types,
permissions and rejected rows; version lifecycle, review and storage cleanup."""

from __future__ import annotations

import hashlib
import io
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq
import pymupdf
import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook
from sqlalchemy import select

from mindweave.backend.config import get_settings
from mindweave.backend.main import app
from mindweave.backend.models import DatasetTable, DatasetVersion
from tests.helpers import (
    API,
    add_member,
    bearer,
    create_dataset,
    create_workspace,
    personal_workspace,
    register,
)

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def xlsx_bytes(sheets: dict[str, list[list[object]]]) -> bytes:
    workbook = Workbook()
    workbook.remove(workbook.active)
    for title, rows in sheets.items():
        sheet = workbook.create_sheet(title)
        for row in rows:
            sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def pdf_bytes(pages: list[str]) -> bytes:
    document = pymupdf.open()
    for text in pages:
        page = document.new_page()
        if text:
            page.insert_text((72, 72), text)
    data = document.tobytes()
    document.close()
    return data


def versions_url(workspace_id: str, dataset_id: str) -> str:
    return f"{API}/workspaces/{workspace_id}/datasets/{dataset_id}/versions"


def upload(
    client: TestClient,
    tokens: dict[str, Any],
    workspace_id: str,
    dataset_id: str,
    filename: str,
    content: bytes,
    *,
    content_type: str = "application/octet-stream",
    expect: int = 201,
) -> dict[str, Any]:
    response = client.post(
        versions_url(workspace_id, dataset_id),
        files={"file": (filename, content, content_type)},
        headers=bearer(tokens),
    )
    assert response.status_code == expect, response.text
    data: dict[str, Any] = response.json()
    return data


def get_dataset(
    client: TestClient, tokens: dict[str, Any], workspace_id: str, dataset_id: str
) -> dict[str, Any]:
    response = client.get(
        f"{API}/workspaces/{workspace_id}/datasets/{dataset_id}", headers=bearer(tokens)
    )
    assert response.status_code == 200, response.text
    data: dict[str, Any] = response.json()
    return data


def _columns_by_name(table: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {column["name"]: column for column in table["columns"]}


def _table_files(db_session: Any, dataset_id: str) -> list[DatasetTable]:
    pid = uuid.UUID(dataset_id)
    version = db_session.scalar(
        select(DatasetVersion)
        .where(DatasetVersion.dataset_id == pid)
        .order_by(DatasetVersion.version.desc())
    )
    assert version is not None
    return list(
        db_session.scalars(
            select(DatasetTable)
            .where(DatasetTable.version_id == version.id)
            .order_by(DatasetTable.ordinal)
        )
    )


# ---------------------------------------------------------------------------
# XLSX: exit condition
# ---------------------------------------------------------------------------


def test_upload_xlsx_records_lineage_types_rejections_and_parquet(
    client: TestClient, db_session: Any
) -> None:
    owner = register(client, "owner@example.com", full_name="Owner")
    owner_id = client.get(f"{API}/auth/me", headers=bearer(owner)).json()["id"]
    workspace = personal_workspace(client, owner)
    wid = workspace["id"]
    dataset = create_dataset(client, owner, wid, "employees")
    did = dataset["id"]
    content = xlsx_bytes(
        {
            "Employees": [
                [
                    "employee_id",
                    "full_name",
                    "department_id",
                    "monthly_salary",
                    "hired_on",
                    "active",
                ],
                ["E001", "Alice Rao", "D1", 85000.50, date(2024, 1, 15), True],
                ["E002", "Bob Sen", "D1", 72000, date(2024, 2, 1), True],
                ["E003", "Cara Iqbal", "D2", 72000, date(2023, 11, 20), False],
                ["E004", "Dev Patel", "D2", "=D2*1.1", date(2024, 3, 1), True],
                [
                    "E005",
                    "Extra Person",
                    "D2",
                    60000,
                    date(2024, 3, 2),
                    True,
                    "extra",
                ],
            ],
            "Departments": [
                ["department_id", "department_name", "budget", "opened_on"],
                ["D1", "Sales", 1000000.50, date(2020, 1, 1)],
                ["D2", "Engineering", 2500000.25, date(2021, 6, 15)],
                ["D3", "Research", 1000000.50, date(2022, 7, 30)],
            ],
        }
    )

    created = upload(client, owner, wid, did, "employees.xlsx", content, content_type=XLSX_MIME)

    assert created["dataset_id"] == did
    assert created["version"] == 1
    assert created["status"] == "ready"
    assert created["source_type"] == "xlsx"
    assert created["source_filename"] == "employees.xlsx"
    assert created["media_type"] == XLSX_MIME
    assert created["size_bytes"] == len(content)
    assert created["fingerprint"] == hashlib.sha256(content).hexdigest()
    assert created["row_count"] == 6
    assert created["table_count"] == 2
    assert created["page_count"] is None
    assert created["rejected_row_count"] == 2
    assert created["external_processing_allowed"] is False
    assert created["error"] is None
    assert created["uploaded_by_id"] == owner_id
    assert created["reviewed_by_id"] is None
    assert created["reviewed_at"] is None
    assert created["completed_at"] is not None

    assert [table["name"] for table in created["tables"]] == ["Employees", "Departments"]
    employees, departments = created["tables"]
    assert employees["kind"] == "data"
    assert employees["row_count"] == 3
    assert employees["column_count"] == 6
    assert employees["rejected_row_count"] == 2
    assert any("formula cell" in warning for warning in employees["warnings"])
    assert any("2 row(s) rejected" in warning for warning in employees["warnings"])
    assert departments["row_count"] == 3
    assert departments["rejected_row_count"] == 0

    emp_cols = _columns_by_name(employees)
    assert list(emp_cols) == [
        "employee_id",
        "full_name",
        "department_id",
        "monthly_salary",
        "hired_on",
        "active",
    ]
    employee_id = emp_cols["employee_id"]
    assert employee_id["inferred_type"] == "string"
    assert employee_id["is_candidate_key"] is True
    assert employee_id["role"] == "key"
    assert employee_id["nullable"] is False
    assert employee_id["null_rate"] == 0.0
    assert employee_id["distinct_count"] == 3
    assert employee_id["allowed_aggregations"] == []
    assert employee_id["stats"] == {
        "min_length": 4,
        "max_length": 4,
        "avg_length": 4.0,
    }
    assert employee_id["sensitivity"] == "sensitive"
    assert employee_id["sensitivity_reason"] == "identifier"

    salary = emp_cols["monthly_salary"]
    assert salary["inferred_type"] == "decimal"
    assert salary["role"] == "measure"
    assert salary["is_candidate_key"] is False
    assert salary["allowed_aggregations"] == ["sum", "mean", "median", "min", "max"]
    assert salary["stats"]["min"] == 72000.0
    assert salary["stats"]["max"] == 85000.5
    assert salary["stats"]["mean"] == pytest.approx(76333.5)
    assert salary["stats"]["p50"] == 72000.0
    assert salary["stats"]["p25"] == 72000.0
    assert salary["stats"]["p75"] == 78500.25
    assert salary["sensitivity"] == "sensitive"
    assert salary["sensitivity_reason"] == "financial amount"

    hired_on = emp_cols["hired_on"]
    assert hired_on["inferred_type"] == "datetime"
    assert hired_on["role"] == "key"
    assert hired_on["stats"] == {
        "min": "2023-11-20T00:00:00",
        "max": "2024-02-01T00:00:00",
    }

    active = emp_cols["active"]
    assert active["inferred_type"] == "boolean"
    assert active["role"] == "attribute"
    assert active["stats"] == {"true_count": 2, "false_count": 1}

    dept_cols = _columns_by_name(departments)
    assert dept_cols["department_name"]["sensitivity"] == "none"
    assert dept_cols["department_name"]["sensitivity_reason"] is None
    budget = dept_cols["budget"]
    assert budget["inferred_type"] == "decimal"
    assert budget["role"] == "measure"
    assert budget["stats"]["mean"] == pytest.approx(1500000.416667)
    assert dept_cols["opened_on"]["inferred_type"] == "datetime"

    # Lineage and storage layout in the database.
    version_row = db_session.scalar(
        select(DatasetVersion).where(DatasetVersion.dataset_id == uuid.UUID(did))
    )
    assert version_row is not None
    assert version_row.raw_path == f"uploads/{wid}/{did}/v1/original.xlsx"
    assert version_row.fingerprint == created["fingerprint"]
    table_rows = _table_files(db_session, did)
    assert [row.name for row in table_rows] == ["Employees", "Departments"]
    assert table_rows[0].parquet_path == f"parquet/{wid}/{did}/v1/00_Employees.parquet"
    assert table_rows[0].rejected_path == f"rejected/{wid}/{did}/v1/00_Employees.parquet"
    assert table_rows[1].parquet_path == f"parquet/{wid}/{did}/v1/01_Departments.parquet"
    assert table_rows[1].rejected_path is None

    storage = get_settings().storage_dir
    parquet = pq.read_table(storage / table_rows[0].parquet_path)
    assert parquet.schema.field("employee_id").type == pa.string()
    assert parquet.schema.field("monthly_salary").type == pa.decimal128(38, 1)
    assert parquet.schema.field("hired_on").type == pa.timestamp("us")
    assert parquet.schema.field("active").type == pa.bool_()
    assert parquet.column("employee_id").to_pylist() == ["E001", "E002", "E003"]
    assert parquet.column("monthly_salary").to_pylist() == [
        Decimal("85000.5"),
        Decimal("72000.0"),
        Decimal("72000.0"),
    ]
    assert parquet.column("hired_on").to_pylist() == [
        datetime(2024, 1, 15),
        datetime(2024, 2, 1),
        datetime(2023, 11, 20),
    ]
    assert parquet.column("active").to_pylist() == [True, True, False]
    assert (storage / table_rows[0].rejected_path).is_file()

    rejected = pq.read_table(storage / table_rows[0].rejected_path)
    assert rejected.column("row_number").to_pylist() == [5, 6]
    reasons = rejected.column("reason").to_pylist()
    assert "no cached value" in reasons[0]
    assert "beyond the header columns" in reasons[1]

    # The dataset registry now points at the active version.
    refreshed = get_dataset(client, owner, wid, did)
    assert refreshed["status"] == "ready"
    assert refreshed["version"] == 1

    listed = client.get(versions_url(wid, did), headers=bearer(owner))
    assert listed.status_code == 200
    items = listed.json()
    assert [item["version"] for item in items] == [1]
    assert items[0]["status"] == "ready"
    assert "tables" not in items[0]

    detail = client.get(f"{versions_url(wid, did)}/1", headers=bearer(owner))
    assert detail.status_code == 200
    assert detail.json() == created
    assert client.get(f"{versions_url(wid, did)}/2", headers=bearer(owner)).status_code == 404


# ---------------------------------------------------------------------------
# CSV / PDF
# ---------------------------------------------------------------------------


def test_upload_csv_profiles_clean_data_and_preserves_leading_zeros(
    client: TestClient, db_session: Any
) -> None:
    owner = register(client, "owner@example.com", full_name="Owner")
    workspace = personal_workspace(client, owner)
    wid = workspace["id"]

    clean = create_dataset(client, owner, wid, "departments")
    csv_text = (
        b"department_name,budget,opened_on,is_active\n"
        b"Sales,100000.50,2020-01-15,true\n"
        b"Engineering,250000,2021-03-01,false\n"
        b"Research,100000.50,2022-07-30,true\n"
    )
    uploaded = upload(
        client,
        owner,
        wid,
        clean["id"],
        "departments.csv",
        csv_text,
        content_type="text/csv",
    )
    assert uploaded["status"] == "ready"
    assert uploaded["source_type"] == "csv"
    assert uploaded["external_processing_allowed"] is True
    assert uploaded["row_count"] == 3
    assert uploaded["table_count"] == 1
    assert uploaded["rejected_row_count"] == 0
    table = uploaded["tables"][0]
    assert table["name"] == "departments"
    assert table["kind"] == "data"

    cols = _columns_by_name(table)
    assert cols["department_name"]["inferred_type"] == "string"
    assert cols["department_name"]["is_candidate_key"] is True
    assert cols["department_name"]["sensitivity"] == "none"
    assert cols["department_name"]["stats"] == {
        "min_length": 5,
        "max_length": 11,
        "avg_length": 8.0,
    }
    budget = cols["budget"]
    assert budget["inferred_type"] == "decimal"
    assert budget["role"] == "measure"
    assert budget["allowed_aggregations"] == ["sum", "mean", "median", "min", "max"]
    assert budget["stats"]["min"] == 100000.5
    assert budget["stats"]["max"] == 250000.0
    assert budget["stats"]["mean"] == pytest.approx(150000.333333)
    assert budget["stats"]["p50"] == 100000.5
    assert budget["sensitivity"] == "none"
    assert cols["opened_on"]["inferred_type"] == "date"
    assert cols["opened_on"]["is_candidate_key"] is True
    assert cols["opened_on"]["allowed_aggregations"] == ["min", "max"]
    assert cols["opened_on"]["stats"] == {
        "min": "2020-01-15",
        "max": "2022-07-30",
    }
    assert cols["is_active"]["inferred_type"] == "boolean"
    assert cols["is_active"]["stats"] == {"true_count": 2, "false_count": 1}

    table_rows = _table_files(db_session, clean["id"])
    parquet = pq.read_table(get_settings().storage_dir / table_rows[0].parquet_path)
    assert parquet.schema.field("budget").type == pa.decimal128(38, 2)
    assert parquet.schema.field("opened_on").type == pa.date32()
    assert parquet.column("budget").to_pylist() == [
        Decimal("100000.50"),
        Decimal("250000.00"),
        Decimal("100000.50"),
    ]
    assert parquet.column("opened_on").to_pylist() == [
        date(2020, 1, 15),
        date(2021, 3, 1),
        date(2022, 7, 30),
    ]

    codes = create_dataset(client, owner, wid, "warehouse_codes")
    uploaded_codes = upload(
        client,
        owner,
        wid,
        codes["id"],
        "warehouse_codes.csv",
        b"code,qty\n001,5\n002,5\n003,10\n",
        content_type="text/csv",
    )
    assert uploaded_codes["status"] == "ready"
    assert uploaded_codes["external_processing_allowed"] is True
    code_table = uploaded_codes["tables"][0]
    code_cols = _columns_by_name(code_table)
    assert code_table["name"] == "warehouse_codes"
    assert code_cols["code"]["inferred_type"] == "string"
    assert code_cols["code"]["is_candidate_key"] is True
    assert code_cols["code"]["role"] == "key"
    assert code_cols["qty"]["inferred_type"] == "integer"
    assert code_cols["qty"]["role"] == "measure"
    assert code_cols["qty"]["stats"]["mean"] == pytest.approx(6.666667)
    code_rows = _table_files(db_session, codes["id"])
    code_parquet = pq.read_table(get_settings().storage_dir / code_rows[0].parquet_path)
    assert code_parquet.column("code").to_pylist() == ["001", "002", "003"]
    assert code_parquet.column("qty").to_pylist() == [5, 5, 10]


def test_upload_pdf_and_review_workflow(client: TestClient) -> None:
    owner = register(client, "owner@example.com", full_name="Owner")
    member = register(client, "member@example.com", full_name="Member")
    viewer = register(client, "viewer@example.com", full_name="Viewer")
    admin = register(client, "admin@example.com", full_name="Admin")
    admin_id = client.get(f"{API}/auth/me", headers=bearer(admin)).json()["id"]
    member_id = client.get(f"{API}/auth/me", headers=bearer(member)).json()["id"]
    workspace = create_workspace(client, owner, "Docs")
    wid = workspace["id"]
    add_member(client, owner, wid, "member@example.com", "member")
    add_member(client, owner, wid, "viewer@example.com", "viewer")
    add_member(client, owner, wid, "admin@example.com", "admin")
    dataset = create_dataset(client, owner, wid, "handbook")
    did = dataset["id"]

    # Both pages have the same character count so char_count is not a candidate key.
    content = pdf_bytes(["Hello MindWeave", "Second page txt"])
    created = upload(
        client, member, wid, did, "handbook.pdf", content, content_type="application/pdf"
    )

    assert created["status"] == "needs_review"
    assert created["source_type"] == "pdf"
    assert created["page_count"] == 2
    assert created["row_count"] == 2
    assert created["table_count"] == 1
    assert created["rejected_row_count"] == 0
    assert created["external_processing_allowed"] is False
    assert created["uploaded_by_id"] == member_id
    table = created["tables"][0]
    assert table["name"] == "pages"
    assert table["kind"] == "document"
    assert table["row_count"] == 2
    assert table["column_count"] == 3
    cols = _columns_by_name(table)
    assert cols["page_number"]["inferred_type"] == "integer"
    assert cols["page_number"]["is_candidate_key"] is True
    assert cols["page_number"]["role"] == "key"
    assert cols["text"]["inferred_type"] == "string"
    assert cols["text"]["sensitivity"] == "needs_review"
    assert cols["text"]["sensitivity_reason"] == "free text column"
    assert cols["text"]["stats"]["min_length"] > 0
    assert cols["char_count"]["inferred_type"] == "integer"
    assert cols["char_count"]["role"] == "measure"
    assert cols["char_count"]["allowed_aggregations"] == [
        "sum",
        "mean",
        "median",
        "min",
        "max",
    ]
    refreshed = get_dataset(client, owner, wid, did)
    assert refreshed["status"] == "needs_review"
    assert refreshed["version"] == 1

    # Upload permissions: viewer cannot upload; member can upload but not review.
    upload(client, viewer, wid, did, "handbook.pdf", content, expect=403)
    duplicate = upload(client, member, wid, did, "handbook.pdf", content, expect=409)
    assert "version 1" in duplicate["detail"]
    review_url = f"{versions_url(wid, did)}/1/review"
    assert (
        client.post(
            review_url,
            json={"external_processing_allowed": True},
            headers=bearer(member),
        ).status_code
        == 403
    )
    assert (
        client.post(
            review_url,
            json={"external_processing_allowed": True},
            headers=bearer(viewer),
        ).status_code
        == 403
    )
    assert (
        client.post(
            review_url,
            json={"external_processing_allowed": True, "extra": 1},
            headers=bearer(admin),
        ).status_code
        == 422
    )
    assert client.post(review_url, json={}, headers=bearer(admin)).status_code == 422
    assert (
        client.post(
            f"{versions_url(wid, did)}/9/review",
            json={"external_processing_allowed": True},
            headers=bearer(admin),
        ).status_code
        == 404
    )

    # Denying external processing records the reviewer but keeps the review flag.
    kept = client.post(
        review_url,
        json={"external_processing_allowed": False},
        headers=bearer(admin),
    )
    assert kept.status_code == 200
    assert kept.json()["status"] == "needs_review"
    assert kept.json()["external_processing_allowed"] is False
    assert kept.json()["reviewed_by_id"] == admin_id
    assert get_dataset(client, owner, wid, did)["status"] == "needs_review"

    approved = client.post(
        review_url,
        json={"external_processing_allowed": True},
        headers=bearer(admin),
    )
    assert approved.status_code == 200, approved.text
    body = approved.json()
    assert body["status"] == "ready"
    assert body["external_processing_allowed"] is True
    assert body["reviewed_by_id"] == admin_id
    assert body["reviewed_at"] is not None
    assert len(body["tables"]) == 1
    assert get_dataset(client, owner, wid, did)["status"] == "ready"

    # An admin can also block external processing again; a ready version stays ready.
    blocked = client.post(
        review_url,
        json={"external_processing_allowed": False},
        headers=bearer(admin),
    )
    assert blocked.status_code == 200
    assert blocked.json()["status"] == "ready"
    assert blocked.json()["external_processing_allowed"] is False

    # A scanned PDF (no text layer) is parsed but flagged for OCR review.
    scan_dataset = create_dataset(client, owner, wid, "scans")
    scanned = upload(
        client,
        owner,
        wid,
        scan_dataset["id"],
        "scan.pdf",
        pdf_bytes(["", ""]),
        content_type="application/pdf",
    )
    assert scanned["status"] == "needs_review"
    assert scanned["external_processing_allowed"] is False
    assert scanned["page_count"] == 2
    assert any(
        "No extractable text found" in warning for warning in scanned["tables"][0]["warnings"]
    )
    assert _columns_by_name(scanned["tables"][0])["text"]["sensitivity"] == "needs_review"


# ---------------------------------------------------------------------------
# Version lifecycle and failed uploads
# ---------------------------------------------------------------------------


def test_failed_versions_dedupe_and_version_lifecycle(client: TestClient, db_session: Any) -> None:
    owner = register(client, "owner@example.com", full_name="Owner")
    workspace = personal_workspace(client, owner)
    wid = workspace["id"]
    dataset = create_dataset(client, owner, wid, "uploads")
    did = dataset["id"]
    assert dataset["status"] == "registered"
    assert dataset["version"] == 1

    broken = b"PK\x03\x04definitely not a workbook"
    failed = upload(client, owner, wid, did, "broken.xlsx", broken)
    assert failed["version"] == 1
    assert failed["status"] == "failed"
    assert failed["table_count"] == 0
    assert failed["row_count"] is None
    assert failed["rejected_row_count"] == 0
    assert failed["tables"] == []
    assert "not a valid .xlsx" in failed["error"]
    assert failed["external_processing_allowed"] is False
    assert failed["completed_at"] is not None
    refreshed = get_dataset(client, owner, wid, did)
    assert refreshed["status"] == "failed"
    assert refreshed["version"] == 1
    review_failed = client.post(
        f"{versions_url(wid, did)}/1/review",
        json={"external_processing_allowed": True},
        headers=bearer(owner),
    )
    assert review_failed.status_code == 409

    csv_a = b"a,b\n1,x\n2,y\n"
    second = upload(client, owner, wid, did, "a.csv", csv_a, content_type="text/csv")
    assert second["version"] == 2
    assert second["status"] == "ready"
    assert second["external_processing_allowed"] is True
    refreshed = get_dataset(client, owner, wid, did)
    assert refreshed["status"] == "ready"
    assert refreshed["version"] == 2

    # Identical content is rejected within the same dataset, including failed files.
    duplicate_a = upload(client, owner, wid, did, "again.csv", csv_a, expect=409)
    assert "version 2" in duplicate_a["detail"]
    duplicate_broken = upload(client, owner, wid, did, "broken-again.xlsx", broken, expect=409)
    assert "version 1" in duplicate_broken["detail"]

    third = upload(
        client,
        owner,
        wid,
        did,
        "b.csv",
        b"a,b\n3,z\n",
        content_type="text/csv",
    )
    assert third["version"] == 3
    assert third["status"] == "ready"
    refreshed = get_dataset(client, owner, wid, did)
    assert refreshed["status"] == "ready"
    assert refreshed["version"] == 3

    listed = client.get(versions_url(wid, did), headers=bearer(owner)).json()
    assert [(item["version"], item["status"]) for item in listed] == [
        (3, "ready"),
        (2, "retired"),
        (1, "failed"),
    ]
    old = client.get(f"{versions_url(wid, did)}/2", headers=bearer(owner))
    assert old.status_code == 200
    assert old.json()["status"] == "retired"
    assert len(old.json()["tables"]) == 1

    # A failed upload does not disturb the active version.
    header_only = upload(client, owner, wid, did, "empty.csv", b"a,b\n", content_type="text/csv")
    assert header_only["version"] == 4
    assert header_only["status"] == "failed"
    assert "no data rows" in header_only["error"]
    refreshed = get_dataset(client, owner, wid, did)
    assert refreshed["status"] == "ready"
    assert refreshed["version"] == 3
    listed = client.get(versions_url(wid, did), headers=bearer(owner)).json()
    assert [(item["version"], item["status"]) for item in listed] == [
        (4, "failed"),
        (3, "ready"),
        (2, "retired"),
        (1, "failed"),
    ]


def test_unexpected_parse_or_persist_errors_are_recorded_as_failed_versions(
    client: TestClient, db_session: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = register(client, "owner@example.com", full_name="Owner")
    workspace = personal_workspace(client, owner)
    wid = workspace["id"]
    dataset = create_dataset(client, owner, wid, "fragile")
    did = dataset["id"]
    storage = get_settings().storage_dir

    def boom(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("disk exploded")

    # A failure while writing Parquet rolls the transaction back, keeps the raw
    # upload as evidence, and records a failed version.
    monkeypatch.setattr("mindweave.backend.versions.service.write_table_parquet", boom)
    failed = upload(client, owner, wid, did, "data.csv", b"n\n1\n", content_type="text/csv")
    assert failed["version"] == 1
    assert failed["status"] == "failed"
    assert "persisting" in failed["error"]
    assert failed["tables"] == []
    assert failed["table_count"] == 0
    version_row = db_session.scalar(
        select(DatasetVersion).where(DatasetVersion.dataset_id == uuid.UUID(did))
    )
    assert version_row is not None
    assert version_row.raw_path == f"uploads/{wid}/{did}/v1/original.csv"
    assert (storage / version_row.raw_path).is_file()
    assert not (storage / "parquet" / wid / did / "v1").exists()
    assert get_dataset(client, owner, wid, did)["status"] == "failed"

    monkeypatch.undo()

    # A valid upload becomes version 2; a later parser crash leaves it active.
    good = upload(client, owner, wid, did, "data2.csv", b"n\n2\n", content_type="text/csv")
    assert good["version"] == 2
    assert good["status"] == "ready"

    monkeypatch.setattr("mindweave.backend.versions.service.parse_file", boom)
    crashed = upload(client, owner, wid, did, "data3.csv", b"n\n3\n", content_type="text/csv")
    assert crashed["version"] == 3
    assert crashed["status"] == "failed"
    assert "unexpected error" in crashed["error"]
    refreshed = get_dataset(client, owner, wid, did)
    assert refreshed["status"] == "ready"
    assert refreshed["version"] == 2


# ---------------------------------------------------------------------------
# Upload validation
# ---------------------------------------------------------------------------


def test_upload_validation_errors_create_no_versions(client: TestClient) -> None:
    owner = register(client, "owner@example.com", full_name="Owner")
    workspace = personal_workspace(client, owner)
    wid = workspace["id"]
    dataset = create_dataset(client, owner, wid, "uploads")
    did = dataset["id"]

    unsupported = upload(client, owner, wid, did, "program.exe", b"hello", expect=415)
    assert "Unsupported file type" in unsupported["detail"]
    upload(client, owner, wid, did, "legacy.xls", b"hello", expect=415)
    bad_xlsx = upload(client, owner, wid, did, "fake.xlsx", b"hello", expect=415)
    assert "valid .xlsx" in bad_xlsx["detail"]
    bad_pdf = upload(client, owner, wid, did, "fake.pdf", b"hello", expect=415)
    assert "valid PDF" in bad_pdf["detail"]
    upload(client, owner, wid, did, "binary.csv", b"a,b\n1,\x002\n", expect=415)
    empty = upload(client, owner, wid, did, "empty.csv", b"", expect=422)
    assert "empty" in empty["detail"].lower()
    # A missing filename is rejected by multipart validation.
    upload(client, owner, wid, did, "", b"a,b\n1,2\n", expect=422)

    # Nothing was persisted for rejected requests.
    listed = client.get(versions_url(wid, did), headers=bearer(owner))
    assert listed.status_code == 200
    assert listed.json() == []
    refreshed = get_dataset(client, owner, wid, did)
    assert refreshed["status"] == "registered"
    assert refreshed["version"] == 1

    # Client-supplied paths are stripped from the stored filename.
    sanitized = upload(
        client,
        owner,
        wid,
        did,
        "C:\\Users\\me\\dept.csv",
        b"x\n1\n",
        content_type="text/csv",
    )
    assert sanitized["source_filename"] == "dept.csv"
    assert sanitized["status"] == "ready"
    assert sanitized["tables"][0]["name"] == "dept"
    refreshed = get_dataset(client, owner, wid, did)
    assert refreshed["status"] == "ready"
    assert refreshed["version"] == 1


def test_ingestion_limits_and_oversize_upload(client: TestClient, db_session: Any) -> None:
    owner = register(client, "owner@example.com", full_name="Owner")
    workspace = personal_workspace(client, owner)
    wid = workspace["id"]
    dataset = create_dataset(client, owner, wid, "limits")
    did = dataset["id"]
    base_settings = get_settings()

    def use(settings: Any) -> None:
        app.dependency_overrides[get_settings] = lambda: settings

    try:
        use(
            base_settings.model_copy(
                update={
                    "max_rows_per_table": 2,
                    "max_workbook_sheets": 1,
                    "max_pdf_pages": 1,
                }
            )
        )
        rows_failed = upload(
            client, owner, wid, did, "rows.csv", b"n\n1\n2\n3\n", content_type="text/csv"
        )
        assert rows_failed["version"] == 1
        assert rows_failed["status"] == "failed"
        assert "row limit" in rows_failed["error"]

        sheets_failed = upload(
            client,
            owner,
            wid,
            did,
            "sheets.xlsx",
            xlsx_bytes({"A": [["x"], [1]], "B": [["x"], [2]]}),
        )
        assert sheets_failed["version"] == 2
        assert sheets_failed["status"] == "failed"
        assert "2 sheets" in sheets_failed["error"]

        pages_failed = upload(
            client,
            owner,
            wid,
            did,
            "pages.pdf",
            pdf_bytes(["one", "two"]),
            content_type="application/pdf",
        )
        assert pages_failed["version"] == 3
        assert pages_failed["status"] == "failed"
        assert "2 pages" in pages_failed["error"]
        assert get_dataset(client, owner, wid, did)["status"] == "failed"

        use(base_settings.model_copy(update={"max_upload_bytes": 1024}))
        oversize = b"n\n" + b"1\n" * 600
        too_large = upload(
            client, owner, wid, did, "large.csv", oversize, content_type="text/csv", expect=413
        )
        assert "maximum upload size" in too_large["detail"]
        assert len(oversize) > 1024

        use(base_settings)
        small = upload(client, owner, wid, did, "small.csv", b"n\n1\n", content_type="text/csv")
        assert small["version"] == 4
        assert small["status"] == "ready"
        refreshed = get_dataset(client, owner, wid, did)
        assert refreshed["status"] == "ready"
        assert refreshed["version"] == 4
        assert len(client.get(versions_url(wid, did), headers=bearer(owner)).json()) == 4
    finally:
        app.dependency_overrides.pop(get_settings, None)

    # The failed versions are recorded lineage, not active data.
    statuses = db_session.scalars(
        select(DatasetVersion.status)
        .where(DatasetVersion.dataset_id == uuid.UUID(did))
        .order_by(DatasetVersion.version)
    ).all()
    assert [status.value for status in statuses] == ["failed", "failed", "failed", "ready"]


# ---------------------------------------------------------------------------
# Permissions and workspace isolation
# ---------------------------------------------------------------------------


def test_ingestion_permissions_and_cross_workspace_isolation(client: TestClient) -> None:
    alice = register(client, "alice@example.com", full_name="Alice")
    mike = register(client, "mike@example.com", full_name="Mike")
    vera = register(client, "vera@example.com", full_name="Vera")
    oscar = register(client, "oscar@example.com", full_name="Oscar")
    workspace = create_workspace(client, alice, "Analytics")
    wid = workspace["id"]
    add_member(client, alice, wid, "mike@example.com", "member")
    add_member(client, alice, wid, "vera@example.com", "viewer")
    dataset = create_dataset(client, alice, wid, "sales")
    did = dataset["id"]
    oscar_ws = personal_workspace(client, oscar)
    oscar_dataset = create_dataset(client, oscar, oscar_ws["id"], "secret")

    # Unauthenticated requests are refused.
    assert client.get(versions_url(wid, did)).status_code == 401
    unauth_upload = client.post(
        versions_url(wid, did), files={"file": ("a.csv", b"n\n1\n", "text/csv")}
    )
    assert unauth_upload.status_code == 401

    # Viewer can read but cannot upload or review.
    upload(client, vera, wid, did, "a.csv", b"n\n1\n", expect=403)
    assert client.get(versions_url(wid, did), headers=bearer(vera)).json() == []

    # Member can upload and read; review stays admin/owner-only.
    created = upload(client, mike, wid, did, "sales.csv", b"n\n1\n", content_type="text/csv")
    assert created["status"] == "ready"
    vera_list = client.get(versions_url(wid, did), headers=bearer(vera))
    assert vera_list.status_code == 200
    assert [item["version"] for item in vera_list.json()] == [1]
    assert client.get(f"{versions_url(wid, did)}/1", headers=bearer(vera)).status_code == 200
    review_url = f"{versions_url(wid, did)}/1/review"
    assert (
        client.post(
            review_url,
            json={"external_processing_allowed": True},
            headers=bearer(mike),
        ).status_code
        == 403
    )
    assert (
        client.post(
            review_url,
            json={"external_processing_allowed": True},
            headers=bearer(alice),
        ).status_code
        == 200
    )

    # Outsiders cannot reach Alice's dataset through any workspace path.
    assert client.get(versions_url(wid, did), headers=bearer(oscar)).status_code == 404
    assert client.get(f"{versions_url(wid, did)}/1", headers=bearer(oscar)).status_code == 404
    upload(client, oscar, wid, did, "x.csv", b"n\n2\n", expect=404)
    assert (
        client.post(
            review_url,
            json={"external_processing_allowed": False},
            headers=bearer(oscar),
        ).status_code
        == 404
    )
    # Under Oscar's own workspace path Alice's dataset id still does not resolve.
    assert client.get(versions_url(oscar_ws["id"], did), headers=bearer(oscar)).status_code == 404
    upload(client, oscar, oscar_ws["id"], did, "x.csv", b"n\n2\n", expect=404)
    # Alice cannot reach Oscar's dataset, even under her own workspace path.
    assert (
        client.get(versions_url(wid, oscar_dataset["id"]), headers=bearer(alice)).status_code == 404
    )
    assert (
        client.get(
            versions_url(oscar_ws["id"], oscar_dataset["id"]), headers=bearer(alice)
        ).status_code
        == 404
    )


# ---------------------------------------------------------------------------
# Storage cleanup
# ---------------------------------------------------------------------------


def test_delete_dataset_and_workspace_remove_ingested_files(
    client: TestClient, db_session: Any
) -> None:
    storage = get_settings().storage_dir
    owner = register(client, "owner@example.com", full_name="Owner")
    workspace = create_workspace(client, owner, "Cleanup")
    wid = workspace["id"]
    keep_ws = create_workspace(client, owner, "Keep")
    keep_dataset = create_dataset(client, owner, keep_ws["id"], "keep")
    upload(client, owner, keep_ws["id"], keep_dataset["id"], "keep.csv", b"n\n1\n")
    keep_dir = storage / "uploads" / keep_ws["id"] / keep_dataset["id"]
    assert keep_dir.is_dir()

    dataset = create_dataset(client, owner, wid, "temp")
    did = dataset["id"]
    upload(client, owner, wid, did, "temp.csv", b"n\n1\n", content_type="text/csv")
    dataset_dir = storage / "uploads" / wid / did
    parquet_dir = storage / "parquet" / wid / did
    rejected_dir = storage / "rejected" / wid / did
    assert (dataset_dir / "v1" / "original.csv").is_file()
    assert (parquet_dir / "v1" / "00_temp.parquet").is_file()
    assert not rejected_dir.exists()  # no rejected rows in this clean upload

    deleted = client.delete(f"{API}/workspaces/{wid}/datasets/{did}", headers=bearer(owner))
    assert deleted.status_code == 204
    assert not dataset_dir.exists()
    assert not parquet_dir.exists()
    assert not rejected_dir.exists()
    pid = uuid.UUID(did)
    assert (
        db_session.scalars(select(DatasetVersion).where(DatasetVersion.dataset_id == pid)).all()
        == []
    )
    version_ids = select(DatasetVersion.id).where(DatasetVersion.dataset_id == pid)
    assert (
        db_session.scalars(
            select(DatasetTable).where(DatasetTable.version_id.in_(version_ids))
        ).all()
        == []
    )
    assert keep_dir.is_dir()

    other = create_dataset(client, owner, wid, "other")
    upload(client, owner, wid, other["id"], "other.csv", b"n\n1\n")
    other_upload = storage / "uploads" / wid / other["id"]
    other_parquet = storage / "parquet" / wid / other["id"]
    assert other_upload.is_dir()
    assert other_parquet.is_dir()

    removed = client.delete(f"{API}/workspaces/{wid}", headers=bearer(owner))
    assert removed.status_code == 204
    assert not other_upload.exists()
    assert not other_parquet.exists()
    assert keep_dir.is_dir()
    assert client.get(f"{API}/workspaces/{wid}", headers=bearer(owner)).status_code == 404
