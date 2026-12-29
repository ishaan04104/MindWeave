"""Generate rich, deterministic MindWeave synthetic demo sources.

Covers every supported asset class:
- SQLite relational database (``employee_directory.sqlite``): departments, employees,
  timesheets, training_records
- Excel analytics workbook (``spend_analytics.xlsx``): vendor_spend, monthly_budgets,
  department_summary
- Word document (``company_policies.docx``): structured Heading1 sections & policy table
- PDF handbook (``company_policies.pdf``): multi-page searchable policy document
- Markdown runbook (``incident_runbook.md``): error codes (E402, INC-471) & playbooks
- Linked CSVs: ``customers.csv``, ``orders.csv``, ``vendors.csv``, ``support_tickets.csv``

Outputs are written to both ``examples/synthetic/`` and ``frontend-next/public/demo/``.
"""

from __future__ import annotations

import csv
import shutil
import sqlite3
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

from openpyxl import Workbook
from pymupdf import Document

REPO_ROOT = Path(__file__).resolve().parents[1]
ROOT = REPO_ROOT / "examples" / "synthetic"
PUBLIC_DEMO = REPO_ROOT / "frontend-next" / "public" / "demo"

DEPARTMENTS = [
    ("D-101", "Engineering", "Avery Stone", 480000, "medium"),
    ("D-102", "Operations", "Mina Patel", 310000, "low"),
    ("D-103", "Finance", "Sam Rivera", 220000, "medium"),
    ("D-104", "Security", "Taylor Chen", 290000, "high"),
]

EMPLOYEES = [
    ("E-3001", "Avery Stone", "D-101", "VP Engineering", 142000, "Seattle", "2022-03-14"),
    ("E-3002", "Jordan Lee", "D-101", "Senior Engineer", 124000, "Seattle", "2023-01-09"),
    ("E-3003", "Priya Nair", "D-101", "Data Engineer", 118000, "Bengaluru", "2023-08-21"),
    ("E-3004", "Lucas Meyer", "D-101", "ML Engineer", 132000, "Berlin", "2024-02-05"),
    ("E-3005", "Mina Patel", "D-102", "Head of Operations", 115000, "Austin", "2021-11-01"),
    ("E-3006", "Noah Brooks", "D-102", "Ops Analyst", 88000, "Austin", "2024-05-12"),
    ("E-3007", "Elena Rossi", "D-102", "Vendor Coordinator", 84000, "Austin", "2024-09-02"),
    ("E-3008", "Sam Rivera", "D-103", "Finance Director", 129000, "Austin", "2022-06-15"),
    ("E-3009", "Hannah Kim", "D-103", "FP&A Analyst", 96000, "Seattle", "2023-10-03"),
    ("E-3010", "Taylor Chen", "D-104", "Security Lead", 136000, "Seattle", "2022-01-20"),
    ("E-3011", "Omar Hassan", "D-104", "Security Engineer", 119000, "London", "2023-07-11"),
    ("E-3012", "Sofia Alvarez", "D-104", "Compliance Specialist", 104000, "Austin", "2024-04-08"),
]

TIMESHEETS = [
    ("TS-01", "E-3001", "2026-01", 160, 12, "Platform Roadmap"),
    ("TS-02", "E-3002", "2026-01", 168, 18, "Core API"),
    ("TS-03", "E-3003", "2026-01", 156, 8, "Data Pipelines"),
    ("TS-04", "E-3004", "2026-01", 164, 14, "RAG Ranking"),
    ("TS-05", "E-3005", "2026-01", 158, 6, "SLA Governance"),
    ("TS-06", "E-3006", "2026-01", 162, 10, "Ticketing Triage"),
    ("TS-07", "E-3007", "2026-01", 154, 4, "Vendor Renewal"),
    ("TS-08", "E-3008", "2026-01", 160, 11, "Q1 Forecast"),
    ("TS-09", "E-3009", "2026-01", 159, 5, "Spend Audit"),
    ("TS-10", "E-3010", "2026-01", 165, 16, "Auth Hardening"),
    ("TS-11", "E-3011", "2026-01", 160, 9, "Incident E402"),
    ("TS-12", "E-3012", "2026-01", 152, 2, "SOC2 Prep"),
    ("TS-13", "E-3002", "2026-02", 162, 15, "Core API"),
    ("TS-14", "E-3004", "2026-02", 166, 17, "RAG Ranking"),
    ("TS-15", "E-3010", "2026-02", 160, 12, "Zero Trust"),
    ("TS-16", "E-3011", "2026-02", 170, 22, "Incident INC-471"),
]

TRAINING_RECORDS = [
    ("TR-01", "E-3001", "Data Privacy Essentials", "2026-01-15", "completed", 96),
    ("TR-02", "E-3002", "Secure Coding OWASP", "2026-01-22", "completed", 92),
    ("TR-03", "E-3003", "SQL Governance", "2026-02-01", "completed", 95),
    ("TR-04", "E-3004", "AI Safety & Redaction", "2026-02-04", "completed", 98),
    ("TR-05", "E-3005", "Vendor Risk Review", "2026-01-18", "completed", 91),
    ("TR-06", "E-3008", "Procurement Controls", "2026-01-28", "completed", 94),
    ("TR-07", "E-3010", "Incident Response Lead", "2026-01-12", "completed", 99),
    ("TR-08", "E-3011", "MFA & Token Forensics", "2026-02-08", "completed", 97),
    ("TR-09", "E-3012", "Compliance Automation", "2026-02-10", "in_progress", 78),
]

CUSTOMERS = [
    ("C-1001", "Northstar Health", "Healthcare", "US-West"),
    ("C-1002", "Bluebird Retail", "Retail", "US-East"),
    ("C-1003", "Cedar Manufacturing", "Manufacturing", "US-Central"),
    ("C-1004", "Harbor Education", "Education", "US-West"),
    ("C-1005", "Summit Logistics", "Logistics", "EU-West"),
]

VENDORS = [
    ("V-2001", "Pinecone Cloud", "Cloud infrastructure", "approved"),
    ("V-2002", "Copperline Security", "Security services", "approved"),
    ("V-2003", "Maple Office Co", "Office supplies", "approved"),
    ("V-2004", "Redwood Consulting", "Professional services", "review"),
    ("V-2005", "VectorGrid Hosting", "GPU & Compute", "approved"),
]


def _write_csv(name: str, headers: list[str], rows: list[tuple[object, ...]]) -> None:
    with (ROOT / name).open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(headers)
        writer.writerows(rows)


def _write_sqlite_employee_db() -> None:
    db_path = ROOT / "employee_directory.sqlite"
    db_path.unlink(missing_ok=True)
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE departments (
                department_id TEXT PRIMARY KEY,
                department_name TEXT NOT NULL,
                owner TEXT NOT NULL,
                annual_budget INTEGER NOT NULL,
                risk_level TEXT NOT NULL
            );
            CREATE TABLE employees (
                employee_id TEXT PRIMARY KEY,
                full_name TEXT NOT NULL,
                department_id TEXT NOT NULL,
                role_title TEXT NOT NULL,
                annual_salary INTEGER NOT NULL,
                location TEXT NOT NULL,
                hire_date TEXT NOT NULL,
                FOREIGN KEY (department_id) REFERENCES departments(department_id)
            );
            CREATE TABLE timesheets (
                timesheet_id TEXT PRIMARY KEY,
                employee_id TEXT NOT NULL,
                month TEXT NOT NULL,
                regular_hours INTEGER NOT NULL,
                overtime_hours INTEGER NOT NULL,
                project_name TEXT NOT NULL,
                FOREIGN KEY (employee_id) REFERENCES employees(employee_id)
            );
            CREATE TABLE training_records (
                record_id TEXT PRIMARY KEY,
                employee_id TEXT NOT NULL,
                course_name TEXT NOT NULL,
                completed_date TEXT NOT NULL,
                status TEXT NOT NULL,
                score INTEGER NOT NULL,
                FOREIGN KEY (employee_id) REFERENCES employees(employee_id)
            );
            """
        )
        conn.executemany("INSERT INTO departments VALUES (?, ?, ?, ?, ?)", DEPARTMENTS)
        conn.executemany("INSERT INTO employees VALUES (?, ?, ?, ?, ?, ?, ?)", EMPLOYEES)
        conn.executemany("INSERT INTO timesheets VALUES (?, ?, ?, ?, ?, ?)", TIMESHEETS)
        conn.executemany("INSERT INTO training_records VALUES (?, ?, ?, ?, ?, ?)", TRAINING_RECORDS)
        conn.commit()
    finally:
        conn.close()


def _write_spend_workbook() -> None:
    workbook = Workbook()
    sheets = {
        "vendor_spend": (
            [
                "spend_id",
                "vendor_id",
                "department_id",
                "department",
                "month",
                "amount",
                "cost_center",
                "category",
            ],
            [
                ("S-4001", "V-2001", "D-101", "Engineering", "2025-11", 13100, "ENG-01", "cloud"),
                ("S-4002", "V-2005", "D-101", "Engineering", "2025-11", 9400, "ENG-02", "compute"),
                ("S-4003", "V-2002", "D-104", "Security", "2025-11", 8200, "SEC-01", "security"),
                ("S-4004", "V-2003", "D-102", "Operations", "2025-11", 2900, "OPS-01", "office"),
                ("S-4005", "V-2001", "D-101", "Engineering", "2025-12", 14800, "ENG-01", "cloud"),
                ("S-4006", "V-2002", "D-104", "Security", "2025-12", 8900, "SEC-01", "security"),
                ("S-4007", "V-2004", "D-103", "Finance", "2025-12", 12200, "FIN-01", "consulting"),
                ("S-4008", "V-2001", "D-101", "Engineering", "2026-01", 14200, "ENG-01", "cloud"),
                ("S-4009", "V-2002", "D-104", "Security", "2026-01", 8600, "SEC-01", "security"),
                ("S-4010", "V-2001", "D-102", "Operations", "2026-01", 5100, "OPS-01", "cloud"),
                ("S-4011", "V-2003", "D-103", "Finance", "2026-02", 2300, "FIN-01", "office"),
                (
                    "S-4012",
                    "V-2004",
                    "D-101",
                    "Engineering",
                    "2026-02",
                    17500,
                    "ENG-01",
                    "consulting",
                ),
                ("S-4013", "V-2002", "D-104", "Security", "2026-02", 9200, "SEC-01", "security"),
                ("S-4014", "V-2005", "D-101", "Engineering", "2026-02", 11800, "ENG-02", "compute"),
                ("S-4015", "V-2001", "D-102", "Operations", "2026-03", 5600, "OPS-01", "cloud"),
                ("S-4016", "V-2004", "D-103", "Finance", "2026-03", 10900, "FIN-01", "consulting"),
            ],
        ),
        "monthly_budgets": (
            [
                "budget_id",
                "department_id",
                "department",
                "month",
                "planned_budget",
                "forecast_spend",
            ],
            [
                ("B-101", "D-101", "Engineering", "2025-11", 25000, 22500),
                ("B-102", "D-101", "Engineering", "2025-12", 26000, 24900),
                ("B-103", "D-101", "Engineering", "2026-01", 28000, 26500),
                ("B-104", "D-101", "Engineering", "2026-02", 28000, 29300),
                ("B-105", "D-102", "Operations", "2026-01", 10000, 8100),
                ("B-106", "D-102", "Operations", "2026-02", 10000, 9200),
                ("B-107", "D-103", "Finance", "2026-02", 14000, 12900),
                ("B-108", "D-104", "Security", "2026-01", 12000, 10800),
                ("B-109", "D-104", "Security", "2026-02", 12000, 11400),
            ],
        ),
        "department_summary": (
            ["department_id", "department", "owner", "annual_budget", "risk_level"],
            DEPARTMENTS,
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
    workbook.save(ROOT / "spend_analytics.xlsx")


def _write_policy_docx() -> None:
    """Write a valid OOXML Word document (.docx) with Heading1 sections and a table."""
    sections: list[tuple[str, list[str]]] = [
        (
            "1. Remote Work and Data Access Policy",
            [
                "Employees accessing restricted personnel records, salary tables, or customer "
                "identifiers must remain on the local-only inference route. Cloud LLM calls "
                "are permitted only after dataset review approval by a workspace admin.",
                "All session tokens expire after 30 minutes and rotate refresh credentials.",
            ],
        ),
        (
            "2. Vendor Spend and Procurement Controls",
            [
                "Any single purchase above 10000 USD requires written sign-off from the "
                "department owner. Purchases above 25000 USD additionally require Finance "
                "Director approval (Sam Rivera).",
                "Redwood Consulting (V-2004) is currently in review status and may not be "
                "renewed without a completed quarterly risk assessment.",
            ],
        ),
        (
            "3. Customer Refund and SLA Policy",
            [
                "Enterprise customers may request a full refund within 30 calendar days of "
                "initial purchase if SLA uptime falls below 99.5 percent. Partial credits "
                "apply automatically when outages exceed 45 minutes.",
                "High-priority support tickets must receive an initial response within 2 hours.",
            ],
        ),
        (
            "4. Incident Response and Error E402",
            [
                "Error E402 indicates an upstream connection timeout or expired auth handshake. "
                "On-call engineers must verify Redis session health, rotate expired tokens, "
                "and record post-incident evidence within one business day.",
                "Ticket INC-471 documents the canonical E402 recovery procedure including "
                "connection pool reset and client retry backoff.",
            ],
        ),
        (
            "5. Employee Onboarding and Training",
            [
                "Every new hire must complete Data Privacy Essentials within 30 days and "
                "Secure Coding OWASP or Procurement Controls within 60 days depending on role.",
            ],
        ),
    ]

    def _p(text: str, heading: bool = False) -> str:
        style = '<w:pPr><w:pStyle w:val="Heading1"/></w:pPr>' if heading else ""
        return f"<w:p>{style}<w:r><w:t>{escape(text)}</w:t></w:r></w:p>"

    body_parts: list[str] = []
    for title, paragraphs in sections:
        body_parts.append(_p(title, heading=True))
        for para in paragraphs:
            body_parts.append(_p(para, heading=False))

    # Include a structured summary table inside the Word doc.
    table_rows = [
        ("Threshold", "Approver", "SLA"),
        ("Under $10,000", "Team Lead", "2 business days"),
        ("$10,000 - $25,000", "Department Owner", "3 business days"),
        ("Above $25,000", "Finance Director", "5 business days"),
    ]
    tbl_xml = ["<w:tbl>"]
    for row in table_rows:
        cells = "".join(
            f"<w:tc><w:p><w:r><w:t>{escape(cell)}</w:t></w:r></w:p></w:tc>" for cell in row
        )
        tbl_xml.append(f"<w:tr>{cells}</w:tr>")
    tbl_xml.append("</w:tbl>")
    body_parts.append("".join(tbl_xml))

    document_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{''.join(body_parts)}<w:sectPr/></w:body></w:document>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        "</Types>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/>'
        "</Relationships>"
    )
    with zipfile.ZipFile(ROOT / "company_policies.docx", "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr("_rels/.rels", rels)
        archive.writestr("word/document.xml", document_xml)


def _write_policy_pdf() -> None:
    document = Document()
    pages = [
        (
            "MindWeave Synthetic Company Policy",
            "This fictional policy document is safe demo content for retrieval, citations, and chat.\n\n"
            "Applies to Engineering, Operations, Finance, and Security workspaces.",
        ),
        (
            "Vendor spend policy",
            "Purchases above 10000 dollars require department owner approval. "
            "Security vendors require a quarterly review. Redwood Consulting (V-2004) is in review "
            "status and must not be renewed without Finance Director approval.",
        ),
        (
            "Access and incident response",
            "Restricted employee data must stay local. Authentication incidents and Error E402 "
            "timeouts are triaged by Security, documented within one business day, and escalated "
            "to the Operations owner when customer impact is possible.",
        ),
        (
            "Refund and SLA policy",
            "Full refunds are honoured within 30 days for verified SLA breaches below 99.5% uptime. "
            "Ticket INC-471 describes the approved retry backoff and recovery workflow.",
        ),
    ]
    for heading, body in pages:
        page = document.new_page()
        page.insert_text((72, 90), heading, fontsize=18)
        page.insert_textbox((72, 130, 520, 520), body, fontsize=12)
    document.save(ROOT / "company_policies.pdf")


def _write_incident_runbook() -> None:
    content = """# Incident E402 Connection Timeout
Error E402 occurs when the upstream gateway times out or drops an authenticated session.
First check Redis availability, confirm token expiry, and apply exponential backoff (max 3 retries).
---
# Ticket INC-471 Escalation Playbook
If E402 affects more than 5% of customer requests for 10 consecutive minutes, page Security Lead
(Taylor Chen) and Operations Owner (Mina Patel). Publish a status update within 30 minutes.
---
# Vendor Spend Escalation
Any unexpected cloud spike over 20% above monthly budget (e.g. Pinecone Cloud or VectorGrid)
must be reviewed with Finance Director (Sam Rivera) before next billing cycle.
"""
    (ROOT / "incident_runbook.md").write_text(content, encoding="utf-8")


def _copy_to_public_demo() -> None:
    PUBLIC_DEMO.mkdir(parents=True, exist_ok=True)
    for item in ROOT.iterdir():
        if item.is_file() and item.name != "README.md":
            shutil.copy2(item, PUBLIC_DEMO / item.name)


def main() -> None:
    ROOT.mkdir(parents=True, exist_ok=True)
    _write_sqlite_employee_db()
    _write_spend_workbook()
    _write_policy_docx()
    _write_policy_pdf()
    _write_incident_runbook()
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
            ("O-5005", "C-1005", "2026-02-19", 21400, "fulfilled"),
        ],
    )
    _write_csv(
        "support_tickets.csv",
        ["ticket_id", "customer_id", "priority", "topic", "resolution"],
        [
            (
                "INC-471",
                "C-1001",
                "high",
                "authentication E402",
                "MFA reset and pool refresh completed",
            ),
            ("T-6002", "C-1002", "medium", "invoice", "Invoice regenerated"),
            ("T-6003", "C-1003", "high", "data export", "Export queued for review"),
            ("T-6004", "C-1004", "low", "training", "Documentation shared"),
            ("T-6005", "C-1005", "high", "refund SLA", "Approved 30-day breach credit"),
        ],
    )
    _copy_to_public_demo()
    print(f"Generated synthetic demo suite in {ROOT} and {PUBLIC_DEMO}")


if __name__ == "__main__":
    main()
