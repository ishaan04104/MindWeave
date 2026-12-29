"""Workspace-scoped multi-step workflow CRUD and execution endpoints."""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import select
from sqlalchemy.orm import Session

from mindweave.analytics.plan import AnalyticsPlan
from mindweave.backend.analytics.service import execute_plan
from mindweave.backend.analytics.sql import execute_sql_with_parity
from mindweave.backend.auth.dependencies import AppSettings, DbSession
from mindweave.backend.models import ProviderCredential, Workflow, WorkflowRun
from mindweave.backend.providers.service import complete, resolve_config
from mindweave.backend.retrieval.service import search as retrieval_search
from mindweave.backend.security.service import record_event
from mindweave.gateway.models import ProviderKind
from mindweave.security.access import Permission, WorkspaceAccess, require_permission

router = APIRouter(prefix="/workspaces/{workspace_id}/workflows", tags=["workflows"])

CanReadWorkflows = Annotated[WorkspaceAccess, Depends(require_permission(Permission.DATASETS_READ))]
CanWriteWorkflows = Annotated[
    WorkspaceAccess, Depends(require_permission(Permission.DATASETS_WRITE))
]


class WorkflowStep(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, StringConstraints(min_length=1, max_length=100)]
    type: Literal["retrieval_search", "analytics_plan", "sql_parity", "llm_summarize"]
    config: dict[str, Any] = Field(default_factory=dict)


class WorkflowCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, StringConstraints(min_length=1, max_length=160)]
    description: str | None = Field(default=None, max_length=2_000)
    steps: list[WorkflowStep] = Field(min_length=1, max_length=10)


class WorkflowUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, StringConstraints(min_length=1, max_length=160)] | None = None
    description: str | None = Field(default=None, max_length=2_000)
    steps: list[WorkflowStep] | None = Field(default=None, min_length=1, max_length=10)


class WorkflowRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    inputs: dict[str, Any] = Field(default_factory=dict)


class WorkflowPublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    workspace_id: UUID
    name: str
    description: str | None
    steps: list[dict[str, Any]]
    schedule_interval_minutes: int | None = None
    next_run_at: datetime | None = None
    last_scheduled_run_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class WorkflowScheduleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    interval_minutes: int | None = Field(default=None, ge=5, le=10_080)


class WorkflowRunPublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    workspace_id: UUID
    workflow_id: UUID
    status: str
    input_payload: dict[str, Any]
    step_results: list[dict[str, Any]]
    error: str | None
    duration_ms: float
    created_at: datetime


def _get_workflow_or_404(db: DbSession, workspace_id: UUID, workflow_id: UUID) -> Workflow:
    workflow = db.scalar(
        select(Workflow).where(Workflow.id == workflow_id, Workflow.workspace_id == workspace_id)
    )
    if workflow is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workflow not found")
    return workflow


@router.get("", response_model=list[WorkflowPublic])
def list_workflows(access: CanReadWorkflows, db: DbSession) -> list[WorkflowPublic]:
    rows = list(
        db.scalars(
            select(Workflow)
            .where(Workflow.workspace_id == access.workspace.id)
            .order_by(Workflow.updated_at.desc())
        )
    )
    return [WorkflowPublic.model_validate(item) for item in rows]


@router.post("", response_model=WorkflowPublic, status_code=status.HTTP_201_CREATED)
def create_workflow(
    payload: WorkflowCreate,
    access: CanWriteWorkflows,
    db: DbSession,
) -> WorkflowPublic:
    workflow = Workflow(
        workspace_id=access.workspace.id,
        name=payload.name,
        description=payload.description,
        steps=[step.model_dump() for step in payload.steps],
        created_by_id=access.user.id,
    )
    db.add(workflow)
    db.commit()
    db.refresh(workflow)
    return WorkflowPublic.model_validate(workflow)


@router.get("/{workflow_id}", response_model=WorkflowPublic)
def get_workflow(
    workflow_id: UUID,
    access: CanReadWorkflows,
    db: DbSession,
) -> WorkflowPublic:
    return WorkflowPublic.model_validate(_get_workflow_or_404(db, access.workspace.id, workflow_id))


@router.put("/{workflow_id}", response_model=WorkflowPublic)
def update_workflow(
    workflow_id: UUID,
    payload: WorkflowUpdate,
    access: CanWriteWorkflows,
    db: DbSession,
) -> WorkflowPublic:
    workflow = _get_workflow_or_404(db, access.workspace.id, workflow_id)
    if payload.name is not None:
        workflow.name = payload.name
    if "description" in payload.model_fields_set:
        workflow.description = payload.description
    if payload.steps is not None:
        workflow.steps = [step.model_dump() for step in payload.steps]
    db.commit()
    db.refresh(workflow)
    return WorkflowPublic.model_validate(workflow)


@router.delete("/{workflow_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_workflow(
    workflow_id: UUID,
    access: CanWriteWorkflows,
    db: DbSession,
) -> Response:
    workflow = _get_workflow_or_404(db, access.workspace.id, workflow_id)
    db.delete(workflow)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{workflow_id}/runs", response_model=list[WorkflowRunPublic])
def list_workflow_runs(
    workflow_id: UUID,
    access: CanReadWorkflows,
    db: DbSession,
    limit: int = Query(default=20, ge=1, le=100),
) -> list[WorkflowRunPublic]:
    _get_workflow_or_404(db, access.workspace.id, workflow_id)
    rows = list(
        db.scalars(
            select(WorkflowRun)
            .where(
                WorkflowRun.workspace_id == access.workspace.id,
                WorkflowRun.workflow_id == workflow_id,
            )
            .order_by(WorkflowRun.created_at.desc())
            .limit(limit)
        )
    )
    return [WorkflowRunPublic.model_validate(item) for item in rows]


@router.put("/{workflow_id}/schedule", response_model=WorkflowPublic)
def set_workflow_schedule(
    workflow_id: UUID,
    payload: WorkflowScheduleRequest,
    access: CanWriteWorkflows,
    db: DbSession,
) -> WorkflowPublic:
    """Enable, update, or disable recurring workflow execution (e.g. nightly = 1440m)."""
    workflow = _get_workflow_or_404(db, access.workspace.id, workflow_id)
    if payload.interval_minutes is None:
        workflow.schedule_interval_minutes = None
        workflow.next_run_at = None
    else:
        workflow.schedule_interval_minutes = payload.interval_minutes
        workflow.next_run_at = datetime.now(UTC) + timedelta(minutes=payload.interval_minutes)
    db.commit()
    db.refresh(workflow)
    return WorkflowPublic.model_validate(workflow)


@router.post("/run-due")
def trigger_due_workflows(
    access: CanWriteWorkflows,
    db: DbSession,
    settings: AppSettings,
) -> dict[str, Any]:
    """Manually trigger any scheduled workflows currently due in this workspace."""
    from mindweave.services.scheduler import run_due_workflows

    executed = run_due_workflows(db, settings=settings, workspace_id=access.workspace.id)
    return {"executed_workflow_ids": executed, "count": len(executed)}


def execute_workflow_steps(
    db: Session,
    *,
    workflow: Workflow,
    inputs: dict[str, Any],
    user_id: UUID | None,
    settings: AppSettings,
) -> WorkflowRun:
    """Execute a saved workflow sequentially with bounded step outputs."""
    started = time.perf_counter()
    step_results: list[dict[str, Any]] = []
    error_message: str | None = None
    context_snippets: list[str] = []
    actor_id = user_id or workflow.created_by_id
    ws_id = workflow.workspace_id

    try:
        for raw_step in workflow.steps:
            step_started = time.perf_counter()
            step_name = str(raw_step.get("name", "step"))
            step_type = str(raw_step.get("type", ""))
            cfg: dict[str, Any] = dict(raw_step.get("config") or {})

            if step_type == "retrieval_search":
                query = str(inputs.get("query") or cfg.get("query") or "").strip()
                strategy = str(cfg.get("strategy", "hybrid"))
                top_k = int(cfg["top_k"]) if isinstance(cfg.get("top_k"), int) else None
                min_conf = (
                    float(cfg["min_confidence"])
                    if isinstance(cfg.get("min_confidence"), (int, float))
                    else None
                )
                res = retrieval_search(
                    db,
                    workspace_id=ws_id,
                    user_id=actor_id,
                    query=query,
                    strategy=strategy,
                    top_k=top_k,
                    min_confidence=min_conf,
                    storage_root=settings.storage_dir,
                    settings=settings,
                )
                context_snippets.extend(
                    f"[{c.dataset_name}/{c.table_name}] {c.excerpt[:400]}"
                    for c in res.citations[:5]
                )
                output: Any = {
                    "strategy": res.strategy.value,
                    "citation_count": len(res.citations),
                    "citations": [
                        {
                            "citation_id": str(c.citation_id),
                            "dataset_name": c.dataset_name,
                            "table_name": c.table_name,
                            "confidence": c.confidence,
                            "excerpt": c.excerpt[:300],
                        }
                        for c in res.citations
                    ],
                }
            elif step_type in {"analytics_plan", "sql_parity"}:
                plan_data = cfg.get("plan") or inputs.get("plan")
                if not isinstance(plan_data, dict):
                    raise ValueError(f"Step '{step_name}' requires a 'plan' object")
                plan = AnalyticsPlan.model_validate(plan_data)
                pd_result = execute_plan(
                    db,
                    workspace_id=ws_id,
                    plan=plan,
                    storage_root=settings.storage_dir,
                    settings=settings,
                )
                if step_type == "sql_parity":
                    sql_res, sql, matches = execute_sql_with_parity(
                        db,
                        workspace_id=ws_id,
                        plan=plan,
                        storage_root=settings.storage_dir,
                        settings=settings,
                        pandas_result=pd_result,
                    )
                    output = {
                        "row_count": sql_res.row_count,
                        "parity_matches": matches,
                        "sql": sql,
                        "rows": sql_res.rows[:20],
                    }
                else:
                    output = {
                        "row_count": pd_result.row_count,
                        "columns": pd_result.columns,
                        "rows": pd_result.rows[:20],
                    }
                context_snippets.append(f"[analytics:{step_name}] rows={output['rows'][:5]}")
            elif step_type == "llm_summarize":
                provider = ProviderKind(str(cfg.get("provider", "ollama")))
                local_only = bool(cfg.get("local_only", True))
                if local_only and provider is not ProviderKind.OLLAMA:
                    raise ValueError("Local-only workflow step can only use Ollama")
                cred = db.scalar(
                    select(ProviderCredential).where(
                        ProviderCredential.workspace_id == ws_id,
                        ProviderCredential.user_id == actor_id,
                        ProviderCredential.provider == provider.value,
                    )
                )
                _spec, base_url, model, api_key = resolve_config(
                    provider,
                    cred,
                    settings,
                    str(cfg["model"]) if cfg.get("model") else None,
                )
                prompt = str(
                    cfg.get("prompt")
                    or inputs.get("query")
                    or "Summarize the workflow findings concisely."
                )
                content = complete(
                    provider,
                    base_url=base_url,
                    model=model,
                    api_key=api_key,
                    messages=[
                        {
                            "role": "system",
                            "content": (
                                "Summarize strictly from the provided workflow step outputs.\n\n"
                                + "\n".join(context_snippets)
                            ),
                        },
                        {"role": "user", "content": prompt},
                    ],
                )
                output = {"provider": provider.value, "model": model, "content": content}
            else:
                raise ValueError(f"Unsupported workflow step type '{step_type}'")

            step_results.append(
                {
                    "name": step_name,
                    "type": step_type,
                    "status": "completed",
                    "duration_ms": round((time.perf_counter() - step_started) * 1000.0, 2),
                    "output": output,
                }
            )
    except Exception as exc:
        error_message = str(exc)[:500]
        step_results.append({"name": "error", "status": "failed", "error": error_message})

    run = WorkflowRun(
        workspace_id=ws_id,
        workflow_id=workflow.id,
        status="failed" if error_message else "completed",
        input_payload=inputs,
        step_results=step_results,
        error=error_message,
        duration_ms=round((time.perf_counter() - started) * 1000.0, 2),
        triggered_by_id=actor_id,
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    record_event(
        db,
        workspace_id=ws_id,
        user_id=actor_id,
        event_type="workflow.executed",
        outcome="failed" if error_message else "allowed",
        metadata={"workflow_id": str(workflow.id), "run_id": str(run.id)},
    )
    return run


@router.post(
    "/{workflow_id}/run", response_model=WorkflowRunPublic, status_code=status.HTTP_201_CREATED
)
def run_workflow(
    workflow_id: UUID,
    payload: WorkflowRunRequest,
    access: CanWriteWorkflows,
    db: DbSession,
    settings: AppSettings,
) -> WorkflowRunPublic:
    """Execute a saved workflow sequentially with bounded step outputs."""
    workflow = _get_workflow_or_404(db, access.workspace.id, workflow_id)
    run = execute_workflow_steps(
        db,
        workflow=workflow,
        inputs=payload.inputs,
        user_id=access.user.id,
        settings=settings,
    )
    return WorkflowRunPublic.model_validate(run)
