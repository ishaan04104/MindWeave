"""Generate small, deterministic MindWeave demo sources.

The files intentionally share IDs and vocabulary so one demo workspace can
exercise ingestion, relationship discovery, analytics, retrieval, citations,
and agent planning without using real personal or company data.
"""

from __future__ import annotations

import csv
from pathlib import Path

from openpyxl import Workbook
from pymupdf import Document

ROOT = Path(__file__).resolve().parents[1] / "examples" / "synthetic"

CUSTOMERS = [
    ("C-1001", "Northstar Health", "Healthcare", "US-West"),
    ("C-1002", "Bluebird Retail", "Retail", "US-East"),
    ("C-1003", "Cedar Manufacturing", "Manufacturing", "US-Central"),
    ("C-1004", "Harbor Education", "Education", "US-West"),
]

VENDORS = [
    ("V-2001", "Pinecone Cloud", "Cloud infrastructure", "approved"),
    ("V-2002", "Copperline Security", "Security services", "approved"),
    ("V-2003", "Maple Office Co", "Office supplies", "approved"),
    ("V-2004", "Redwood Consulting", "Professional services", "review"),
]


def _write_csv(name: str, headers: list[str], rows: list[tuple[object, ...]]) -> None:
    with (ROOT / name).open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(headers)
        writer.writerows(rows)


def _write_workbook() -> None:
    workbook = Workbook()
    sheets = {
        "employees": (
            ["employee_id", "name", "department", "manager_id", "salary", "location"],
            [
                ("E-3001", "Avery Stone", "Engineering", "", 128000, "Seattle"),
                ("E-3002", "Jordan Lee", "Engineering", "E-3001", 112000, "Seattle"),
                ("E-3003", "Mina Patel", "Operations", "", 104000, "Austin"),
                ("E-3004", "Sam Rivera", "Finance", "E-3003", 98000, "Austin"),
                ("E-3005", "Taylor Chen", "Security", "E-3001", 119000, "Seattle"),
            ],
        ),
        "vendor_spend": (
            ["spend_id", "vendor_id", "department", "month", "amount", "cost_center"],
            [
                ("S-4001", "V-2001", "Engineering", "2026-01", 14200, "ENG-01"),
                ("S-4002", "V-2002", "Security", "2026-01", 8600, "SEC-01"),
                ("S-4003", "V-2001", "Operations", "2026-01", 5100, "OPS-01"),
                ("S-4004", "V-2003", "Finance", "2026-02", 2300, "FIN-01"),
                ("S-4005", "V-2004", "Engineering", "2026-02", 17500, "ENG-01"),
                ("S-4006", "V-2002", "Security", "2026-02", 9200, "SEC-01"),
            ],
        ),
        "departments": (
            ["department", "owner", "annual_budget", "risk_level"],
            [
                ("Engineering", "Avery Stone", 420000, "medium"),
                ("Operations", "Mina Patel", 280000, "low"),
                ("Finance", "Sam Rivera", 190000, "medium"),
                ("Security", "Taylor Chen", 240000, "high"),
            ],
        ),
    }
    first = True
    for title, (headers, rows) in sheets.items():
        sheet = workbook.active if first else workbook.create_sheet()
        first = False
        sheet.title = title
        sheet.append(headers)
        for row in rows:
            sheet.append(row)
    workbook.save(ROOT / "vendor_spend_and_employees.xlsx")


def _write_policy_pdf() -> None:
    document = Document()
    pages = [
        (
            "MindWeave Synthetic Company Policy",
            "This fictional policy document is safe demo content for retrieval and chat.",
        ),
        (
            "Vendor spend policy",
            "Purchases above 10000 dollars require department owner approval. "
            "Security vendors require a quarterly review. Redwood Consulting is in review "
            "status and must not be renewed without Finance approval.",
        ),
        (
            "Access and incident response",
            "Restricted employee data must stay local. Authentication incidents are "
            "triaged by Security, documented within one business day, and escalated to "
            "the Operations owner when customer impact is possible.",
        ),
    ]
    for heading, body in pages:
        page = document.new_page()
        page.insert_text((72, 90), heading, fontsize=18)
        page.insert_textbox((72, 130, 520, 500), body, fontsize=12)
    document.save(ROOT / "company_policies.pdf")


def main() -> None:
    ROOT.mkdir(parents=True, exist_ok=True)
    _write_csv(
        "customers.csv",
        ["customer_id", "customer_name", "industry", "region"],
        CUSTOMERS,
    )
    _write_csv(
        "vendors.csv",
        ["vendor_id", "vendor_name", "category", "status"],
        VENDORS,
    )
    _write_csv(
        "orders.csv",
        ["order_id", "customer_id", "order_date", "amount", "status"],
        [
            ("O-5001", "C-1001", "2026-01-12", 18400, "fulfilled"),
            ("O-5002", "C-1002", "2026-01-18", 7200, "fulfilled"),
            ("O-5003", "C-1003", "2026-02-03", 29100, "pending"),
            ("O-5004", "C-1004", "2026-02-11", 9600, "fulfilled"),
        ],
    )
    _write_csv(
        "support_tickets.csv",
        ["ticket_id", "customer_id", "priority", "topic", "resolution"],
        [
            ("T-6001", "C-1001", "high", "authentication", "MFA reset completed"),
            ("T-6002", "C-1002", "medium", "invoice", "Invoice regenerated"),
            ("T-6003", "C-1003", "high", "data export", "Export queued for review"),
            ("T-6004", "C-1004", "low", "training", "Documentation shared"),
        ],
    )
    _write_workbook()
    _write_policy_pdf()
    print(f"Generated synthetic demo sources in {ROOT}")


if __name__ == "__main__":
    main()
