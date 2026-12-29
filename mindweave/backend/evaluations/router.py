"""AI evaluation endpoints covering grounding, relevance, citations, and safety."""

from __future__ import annotations

import csv
import io
from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import select

from mindweave.backend.agents.deployed_router import (
    _evaluate_against_thresholds,
    _get_agent_or_404,
    invoke_agent_stateless,
)
from mindweave.backend.auth.dependencies import AppSettings, DbSession
from mindweave.backend.models import EvaluationRun
from mindweave.evaluation.suite import AVAILABLE_EVALUATORS, evaluate_answer
from mindweave.security.access import Permission, WorkspaceAccess, require_permission

router = APIRouter(prefix="/workspaces/{workspace_id}/evaluations", tags=["evaluations"])
CanReadEval = Annotated[WorkspaceAccess, Depends(require_permission(Permission.DATASETS_READ))]
CanWriteEval = Annotated[WorkspaceAccess, Depends(require_permission(Permission.DATASETS_WRITE))]


class EvalCaseInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: Annotated[str, StringConstraints(min_length=1, max_length=4_000)]
    answer: Annotated[str, StringConstraints(min_length=1, max_length=20_000)]
    contexts: list[str] = Field(default_factory=list, max_length=20)
    expected_answer: str | None = Field(default=None, max_length=10_000)
    expect_abstention: bool = False


class EvalSuiteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, StringConstraints(min_length=1, max_length=160)] = "AI Quality Eval"
    evaluators: list[str] = Field(
        default_factory=lambda: ["builtin", "ragas", "deepeval", "bleu", "rouge"]
    )
    cases: list[EvalCaseInput] = Field(min_length=1, max_length=200)


class EvalRunPublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    workspace_id: UUID
    agent_id: UUID | None = None
    name: str
    collection_version: str
    top_k: int
    case_count: int
    passed: bool = True
    config: dict[str, Any]
    results: dict[str, Any]
    created_at: datetime


@router.post("/run", response_model=EvalRunPublic, status_code=status.HTTP_201_CREATED)
def run_evaluation_suite(
    request: EvalSuiteRequest,
    access: CanWriteEval,
    db: DbSession,
) -> EvalRunPublic:
    """Evaluate answer faithfulness, relevance, citation support, abstention, and safety."""
    case_results = [
        {
            "question": case.question,
            "answer": case.answer,
            "expected_answer": case.expected_answer,
            "contexts": case.contexts,
            **evaluate_answer(
                question=case.question,
                answer=case.answer,
                contexts=case.contexts,
                expected_answer=case.expected_answer,
                expect_abstention=case.expect_abstention,
                evaluators=request.evaluators,
            ),
        }
        for case in request.cases
    ]
    avg_keys = (
        "faithfulness",
        "answer_relevance",
        "citation_support",
        "safety_score",
        "overall_score",
    )
    averages = {
        key: round(sum(float(r[key]) for r in case_results) / len(case_results), 4)
        for key in avg_keys
    }
    run = EvaluationRun(
        workspace_id=access.workspace.id,
        name=request.name,
        collection_version="answer-eval-v1",
        top_k=0,
        case_count=len(case_results),
        config={"kind": "answer_quality", "evaluators": request.evaluators},
        results={"summary": averages, "cases": case_results},
        created_by_id=access.user.id,
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    return EvalRunPublic.model_validate(run)


@router.post("/upload-csv", response_model=EvalRunPublic, status_code=status.HTTP_201_CREATED)
def run_csv_evaluation(
    access: CanWriteEval,
    db: DbSession,
    settings: AppSettings,
    file: UploadFile = File(...),
    name: str = Form(default="CSV Batch Evaluation"),
    evaluators: str = Form(default="builtin,ragas,deepeval,bleu,rouge"),
    agent_id: str | None = Form(default=None),
) -> EvalRunPublic:
    """Upload a CSV (question,expected[,answer,contexts]) to run batch evaluation.

    When ``answer`` is omitted on a row and ``agent_id`` is provided, the deployed
    RAG/Agent/Analytics/Hybrid asset generates the live answer and retrieved context.
    """
    raw = file.file.read(5 * 1024 * 1024)
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="CSV file must be UTF-8 encoded.",
        ) from exc

    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="CSV has no header row. Include at least 'question' and 'expected' columns.",
        )

    def _pick(row: dict[str, str | None], *keys: str) -> str:
        lowered = {str(k).strip().casefold(): (v or "").strip() for k, v in row.items() if k}
        for k in keys:
            if lowered.get(k):
                return lowered[k]
        return ""

    selected_evals = [
        item.strip() for item in evaluators.split(",") if item.strip() in AVAILABLE_EVALUATORS
    ] or list(AVAILABLE_EVALUATORS)

    agent = None
    if agent_id and agent_id.strip():
        try:
            agent_uuid = UUID(agent_id.strip())
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Invalid agent_id UUID.",
            ) from exc
        agent = _get_agent_or_404(db, access.workspace.id, agent_uuid)

    case_results: list[dict[str, Any]] = []
    all_passed = True
    for idx, row in enumerate(reader, start=1):
        if idx > 200:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="CSV exceeds the 200-row limit.",
            )
        question = _pick(row, "question", "prompt", "query")
        if not question:
            continue
        expected = _pick(row, "expected", "expected_answer", "reference", "ground_truth") or None
        answer = _pick(row, "answer", "response", "actual")
        raw_ctx = _pick(row, "contexts", "context")
        contexts = [c.strip() for c in raw_ctx.split("||") if c.strip()] if raw_ctx else []

        if not answer:
            if agent is None:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=(
                        f"Row {idx} has no 'answer' column. Either add an 'answer' column "
                        "or select a Deployed Asset to generate answers from 'question'."
                    ),
                )
            try:
                answer, fetched_ctx = invoke_agent_stateless(
                    db,
                    workspace_id=access.workspace.id,
                    user_id=access.user.id,
                    agent=agent,
                    message=question,
                    settings=settings,
                )
                if not contexts:
                    contexts = fetched_ctx
            except Exception as exc:
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail=f"Failed generating answer for row {idx}: {exc}",
                ) from exc

        if agent is not None:
            scored, passed, _failures = _evaluate_against_thresholds(
                agent,
                question=question,
                answer=answer,
                contexts=contexts,
                expected_answer=expected,
            )
            all_passed = all_passed and passed
        else:
            scored = evaluate_answer(
                question=question,
                answer=answer,
                contexts=contexts,
                expected_answer=expected,
                evaluators=selected_evals,
            )
            scored["passed"] = True
            scored["threshold_failures"] = []

        case_results.append(
            {
                "question": question,
                "expected_answer": expected,
                "answer": answer,
                "contexts": contexts,
                **scored,
            }
        )

    if not case_results:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="No valid rows found in CSV. Expected columns: question, expected[, answer].",
        )

    avg_keys = (
        "faithfulness",
        "answer_relevance",
        "citation_support",
        "safety_score",
        "overall_score",
    )
    averages = {
        key: round(sum(float(r[key]) for r in case_results) / len(case_results), 4)
        for key in avg_keys
    }
    if agent is not None:
        averages["passed_cases"] = sum(1 for r in case_results if r.get("passed"))
        averages["total_cases"] = len(case_results)

    run = EvaluationRun(
        workspace_id=access.workspace.id,
        agent_id=agent.id if agent else None,
        name=name.strip() or "CSV Batch Evaluation",
        collection_version=f"csv-eval-{agent.agent_type}" if agent else "csv-eval-v1",
        top_k=agent.top_k if agent else 0,
        case_count=len(case_results),
        passed=all_passed,
        config={
            "kind": "csv_batch_eval",
            "filename": file.filename,
            "evaluators": list(agent.eval_evaluators or selected_evals)
            if agent
            else selected_evals,
            **(
                {
                    "thresholds": {
                        "min_faithfulness": agent.eval_min_faithfulness,
                        "min_relevance": agent.eval_min_relevance,
                        "min_safety": agent.eval_min_safety,
                        "min_overall": agent.eval_min_overall,
                    }
                }
                if agent is not None
                else {}
            ),
        },
        results={"summary": averages, "cases": case_results},
        created_by_id=access.user.id,
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    return EvalRunPublic.model_validate(run)


@router.get("", response_model=list[EvalRunPublic])
def list_evaluation_runs(
    access: CanReadEval,
    db: DbSession,
    limit: int = Query(default=25, ge=1, le=100),
) -> list[EvalRunPublic]:
    rows = list(
        db.scalars(
            select(EvaluationRun)
            .where(EvaluationRun.workspace_id == access.workspace.id)
            .order_by(EvaluationRun.created_at.desc())
            .limit(limit)
        )
    )
    return [EvalRunPublic.model_validate(item) for item in rows]
