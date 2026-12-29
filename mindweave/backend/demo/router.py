"""Seed a complete synthetic demo workspace with one ready-to-use asset of every kind."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select

from mindweave.backend.auth.dependencies import AppSettings, DbSession
from mindweave.backend.config import REPO_ROOT
from mindweave.backend.models import Dataset, DeployedAgent, Workflow
from mindweave.backend.relationships.service import discover_relationships_safe
from mindweave.backend.retrieval.service import (
    build_rag_index,
    get_or_create_rag_config,
    run_workspace_benchmark,
    search,
)
from mindweave.backend.schemas.retrieval import (
    BenchmarkCaseInput,
    BenchmarkRunRequest,
    RagIndexBuildRequest,
)
from mindweave.backend.versions.service import DuplicateVersionError, ingest_upload
from mindweave.ingestion.runner import source_type_for_filename
from mindweave.security.access import Permission, WorkspaceAccess, require_permission

router = APIRouter(prefix="/workspaces/{workspace_id}/demo", tags=["demo"])
CanSeed = Annotated[WorkspaceAccess, Depends(require_permission(Permission.DATASETS_WRITE))]

DEMO_DIR = REPO_ROOT / "examples" / "synthetic"

DEMO_FILES: tuple[tuple[str, str, str], ...] = (
    (
        "Employee Directory DB",
        "employee_directory.sqlite",
        "Relational SQLite database: departments, employees, timesheets, training_records",
    ),
    (
        "Spend Analytics Workbook",
        "spend_analytics.xlsx",
        "Multi-sheet Excel workbook: vendor_spend, monthly_budgets, department_summary",
    ),
    (
        "Company Policies (Word)",
        "company_policies.docx",
        "Structured Word (.docx) policy handbook with headings and procurement threshold table",
    ),
    (
        "Company Policies (PDF)",
        "company_policies.pdf",
        "Multi-page PDF policy document for RAG retrieval and citation verification",
    ),
    (
        "Incident Runbook (Markdown)",
        "incident_runbook.md",
        "Delimiter-separated runbook for Error E402 and ticket INC-471",
    ),
    ("Demo Customers", "customers.csv", "Synthetic customer accounts linked to orders & tickets"),
    ("Demo Orders", "orders.csv", "Synthetic customer order amounts and statuses"),
    ("Demo Vendors", "vendors.csv", "Synthetic vendor catalog including review-status vendors"),
    ("Demo Support Tickets", "support_tickets.csv", "Support tickets with INC-471 & E402"),
)


@router.post("/seed", status_code=status.HTTP_201_CREATED)
def seed_synthetic_workspace(
    access: CanSeed,
    db: DbSession,
    settings: AppSettings,
) -> dict[str, Any]:
    """Seed SQL DB, Excel, Word, PDF, Markdown, CSVs, RAG index, Workflows, Agents & Benchmark."""
    if not DEMO_DIR.exists():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Synthetic demo files missing. Run scripts/generate_synthetic_demo.py",
        )

    ws_id = access.workspace.id
    user_id = access.user.id
    created_datasets: list[str] = []
    reused_datasets: list[str] = []

    for name, filename, description in DEMO_FILES:
        file_path: Path = DEMO_DIR / filename
        if not file_path.exists():
            continue
        dataset = db.scalar(
            select(Dataset).where(Dataset.workspace_id == ws_id, Dataset.name == name)
        )
        if dataset is None:
            dataset = Dataset(
                workspace_id=ws_id,
                name=name,
                description=description,
                created_by_id=user_id,
            )
            db.add(dataset)
            db.commit()
            db.refresh(dataset)
        if dataset.status.value in {"ready", "needs_review"}:
            reused_datasets.append(name)
            continue
        source_type = source_type_for_filename(filename)
        try:
            with file_path.open("rb") as handle:
                ingest_upload(
                    db=db,
                    dataset=dataset,
                    uploaded_by_id=user_id,
                    filename=filename,
                    source_type=source_type,
                    fileobj=handle,
                    settings=settings,
                )
            created_datasets.append(name)
        except DuplicateVersionError:
            reused_datasets.append(name)

    discover_relationships_safe(db, workspace_id=ws_id, storage_root=settings.storage_dir)

    # Ensure RAG config uses section chunking + hybrid RRF and build vector index.
    cfg = get_or_create_rag_config(db, ws_id)
    cfg.chunking_strategy = "section"
    cfg.retrieval_strategy = "hybrid"
    cfg.top_k = 5
    cfg.rrf_k = 60
    db.commit()

    index = build_rag_index(
        db,
        workspace_id=ws_id,
        user_id=user_id,
        storage_root=settings.storage_dir,
        settings=settings,
        request=RagIndexBuildRequest(
            embedding_provider="local_tfidf",  # type: ignore[arg-type]
            chunking_strategy="section",  # type: ignore[arg-type]
        ),
    )

    # Seed starter Workflows (idempotent by name).
    starter_workflows: list[dict[str, Any]] = [
        {
            "name": "Spend & Policy Review",
            "description": "Retrieve vendor spend policy, aggregate Excel spend by department, "
            "and verify exact Pandas vs DuckDB SQL parity.",
            "steps": [
                {
                    "name": "policy_lookup",
                    "type": "retrieval_search",
                    "config": {
                        "query": "Redwood Consulting vendor spend approval",
                        "strategy": "hybrid",
                        "top_k": 4,
                    },
                },
                {
                    "name": "spend_by_department",
                    "type": "sql_parity",
                    "config": {
                        "plan": {
                            "engine": "pandas",
                            "dataset": "Spend Analytics Workbook",
                            "source": "vendor_spend",
                            "steps": [
                                {
                                    "op": "group_by",
                                    "keys": ["department"],
                                    "metrics": [
                                        {
                                            "fn": "sum",
                                            "col": "amount",
                                            "as": "total_spend",
                                        },
                                        {
                                            "fn": "count",
                                            "col": "spend_id",
                                            "as": "txn_count",
                                        },
                                    ],
                                },
                                {
                                    "op": "sort",
                                    "by": ["total_spend"],
                                    "ascending": [False],
                                },
                                {"op": "limit", "rows": 10},
                            ],
                        }
                    },
                },
            ],
        },
        {
            "name": "Incident E402 Triage",
            "description": "Combine exact code lookup (E402 / INC-471) with hybrid runbook search.",
            "steps": [
                {
                    "name": "runbook_lookup",
                    "type": "retrieval_search",
                    "config": {"query": "Error E402 INC-471 recovery", "strategy": "hybrid"},
                },
                {
                    "name": "ticket_summary",
                    "type": "analytics_plan",
                    "config": {
                        "plan": {
                            "engine": "pandas",
                            "dataset": "Demo Support Tickets",
                            "source": "support_tickets",
                            "steps": [
                                {
                                    "op": "select",
                                    "columns": ["ticket_id", "priority", "topic", "resolution"],
                                },
                                {"op": "limit", "rows": 10},
                            ],
                        }
                    },
                },
            ],
        },
    ]

    seeded_workflows: list[str] = []
    for wf_def in starter_workflows:
        existing = db.scalar(
            select(Workflow).where(Workflow.workspace_id == ws_id, Workflow.name == wf_def["name"])
        )
        if existing is None:
            db.add(
                Workflow(
                    workspace_id=ws_id,
                    name=wf_def["name"],
                    description=wf_def["description"],
                    steps=wf_def["steps"],
                    created_by_id=user_id,
                )
            )
            seeded_workflows.append(wf_def["name"])
    db.commit()

    # Seed one ready-to-use deployment of EVERY blueprint type (idempotent by name).
    starter_agents: list[dict[str, Any]] = [
        {
            "name": "Company Policy RAG",
            "description": (
                "Standalone RAG app scoped to Word & PDF policy docs and Markdown runbooks "
                "using Hybrid RRF."
            ),
            "agent_type": "rag",
            "system_prompt": (
                "You are a grounded RAG answer engine for MindWeave policies and runbooks. "
                "Answer ONLY using the retrieved excerpts. Include bracketed citation numbers "
                "like [1] and state clearly when evidence is missing."
            ),
            "provider": "ollama",
            "model": "qwen2.5:1.5b",
            "temperature": 0.1,
            "local_only": True,
            "use_rag": True,
            "sql_enabled": False,
            "selected_datasets": [
                "Company Policies (Word)",
                "Company Policies (PDF)",
                "Incident Runbook (Markdown)",
            ],
            "rag_strategy": "hybrid",
            "top_k": 5,
            "min_confidence": 0.05,
            "rrf_k": 60,
            "allowed_tools": ["retrieval_search"],
            "status": "deployed",
        },
        {
            "name": "Policy & Operations Assistant",
            "description": (
                "Custom AI agent with tailored instructions for policy guidance and "
                "operational reviews."
            ),
            "agent_type": "agent",
            "system_prompt": (
                "You are MindWeave's Policy & Operations Assistant. Answer strictly using the "
                "retrieved company policy documents (Word & PDF) and incident runbooks. "
                "Always cite document sections and approval thresholds verbatim."
            ),
            "provider": "ollama",
            "model": "qwen2.5:1.5b",
            "temperature": 0.2,
            "local_only": True,
            "use_rag": True,
            "sql_enabled": False,
            "selected_datasets": [],
            "rag_strategy": "hybrid",
            "top_k": 5,
            "min_confidence": 0.05,
            "rrf_k": 60,
            "allowed_tools": ["list_datasets", "retrieval_search"],
            "status": "deployed",
        },
        {
            "name": "Spend & Employee SQL Bot",
            "description": (
                "Analytics bot running verified Pandas + DuckDB SQL queries over Employee "
                "Directory DB and Spend Analytics Excel."
            ),
            "agent_type": "analytics",
            "system_prompt": (
                "You are a precise SQL & Analytics Bot. Explain ONLY the exact numbers returned "
                "by the verified Pandas + DuckDB SQL execution table. Never invent or round "
                "figures outside the returned rows."
            ),
            "provider": "ollama",
            "model": "qwen2.5:1.5b",
            "temperature": 0.0,
            "local_only": True,
            "use_rag": False,
            "sql_enabled": True,
            "selected_datasets": [
                "Employee Directory DB",
                "Spend Analytics Workbook",
                "Demo Orders",
            ],
            "rag_strategy": "exact_field",
            "top_k": 5,
            "min_confidence": 0.0,
            "rrf_k": 60,
            "allowed_tools": ["get_schema", "execute_analytics_plan"],
            "status": "deployed",
        },
        {
            "name": "MindWeave Copilot (RAG + SQL + Tools)",
            "description": (
                "Full multi-tool agent combining Hybrid RAG, SQL/Excel analytics, and "
                "schema discovery."
            ),
            "agent_type": "hybrid",
            "system_prompt": (
                "You are MindWeave Copilot, an enterprise AI assistant with both document RAG "
                "and verified SQL/Excel analytics tools. Clearly separate exact SQL numbers "
                "from policy citations, and flag review-status vendors like Redwood Consulting."
            ),
            "provider": "ollama",
            "model": "qwen2.5:1.5b",
            "temperature": 0.1,
            "local_only": True,
            "use_rag": True,
            "sql_enabled": True,
            "selected_datasets": [],
            "rag_strategy": "hybrid",
            "top_k": 5,
            "min_confidence": 0.05,
            "rrf_k": 60,
            "allowed_tools": [
                "list_datasets",
                "get_schema",
                "list_relationships",
                "retrieval_search",
                "execute_analytics_plan",
            ],
            "status": "deployed",
        },
    ]

    seeded_agents: list[str] = []
    for ag_def in starter_agents:
        existing_ag = db.scalar(
            select(DeployedAgent).where(
                DeployedAgent.workspace_id == ws_id, DeployedAgent.name == ag_def["name"]
            )
        )
        if existing_ag is None:
            new_ag = DeployedAgent(workspace_id=ws_id, created_by_id=user_id, **ag_def)
            db.add(new_ag)
            db.flush()
            if new_ag.use_rag or new_ag.agent_type in {"rag", "hybrid"}:
                build_rag_index(
                    db,
                    workspace_id=ws_id,
                    user_id=user_id,
                    storage_root=settings.storage_dir,
                    settings=settings,
                    agent_id=new_ag.id,
                    selected_datasets=new_ag.selected_datasets or None,
                    request=RagIndexBuildRequest(
                        embedding_provider="local_tfidf",  # type: ignore[arg-type]
                        chunking_strategy="section",  # type: ignore[arg-type]
                    ),
                )
            seeded_agents.append(ag_def["name"])
    db.commit()

    # Run one real labelled benchmark using top retrieved chunk IDs so the Evaluation tab has data.
    benchmark_id: str | None = None
    e402_hits = search(
        db,
        workspace_id=ws_id,
        user_id=user_id,
        query="E402 connection timeout INC-471",
        strategy="hybrid",
        top_k=2,
        storage_root=settings.storage_dir,
        settings=settings,
    )
    refund_hits = search(
        db,
        workspace_id=ws_id,
        user_id=user_id,
        query="vendor spend approval 10000 Redwood",
        strategy="hybrid",
        top_k=2,
        storage_root=settings.storage_dir,
        settings=settings,
    )
    cases: list[BenchmarkCaseInput] = []
    if e402_hits.citations and e402_hits.citations[0].chunk_id:
        cases.append(
            BenchmarkCaseInput(
                query="E402 connection timeout INC-471",
                relevant_chunk_ids=[e402_hits.citations[0].chunk_id],
            )
        )
    if refund_hits.citations and refund_hits.citations[0].chunk_id:
        cases.append(
            BenchmarkCaseInput(
                query="vendor spend approval 10000 Redwood",
                relevant_chunk_ids=[refund_hits.citations[0].chunk_id],
            )
        )
    if cases:
        bench = run_workspace_benchmark(
            db,
            workspace_id=ws_id,
            user_id=user_id,
            storage_root=settings.storage_dir,
            settings=settings,
            request=BenchmarkRunRequest(
                name="Synthetic Policy & E402 Benchmark",
                top_k=3,
                cases=cases,
            ),
        )
        benchmark_id = str(bench.id)

    return {
        "created_datasets": created_datasets,
        "reused_datasets": reused_datasets,
        "rag_index_id": str(index.id),
        "rag_chunk_count": index.chunk_count,
        "seeded_workflows": seeded_workflows,
        "seeded_agents": seeded_agents,
        "benchmark_id": benchmark_id,
    }
