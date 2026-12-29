"""Deployed Studio asset CRUD and execution (RAG Apps, Agents, Analytics Bots, Hybrid)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import select

from mindweave.backend.agents.sql_tool import run_nl_analytics_query
from mindweave.backend.auth.dependencies import AppSettings, DbSession
from mindweave.backend.memory.service import (
    add_message,
    add_result_reference,
    create_thread,
    get_thread,
    maybe_remember,
    memory_prompt_block,
)
from mindweave.backend.models import Dataset, DeployedAgent, EvaluationRun, ProviderCredential
from mindweave.backend.providers.service import (
    GuardrailBlockedError,
    ProviderError,
    complete,
    resolve_config,
)
from mindweave.backend.retrieval.service import (
    build_rag_index,
    get_rag_index_status,
)
from mindweave.backend.retrieval.service import search as retrieval_search
from mindweave.backend.schemas.memory import MessageCreate, ResultReferenceCreate, ThreadCreate
from mindweave.backend.schemas.retrieval import (
    RagIndexBuildRequest,
    RagIndexPublic,
    RagIndexStatusPublic,
)
from mindweave.backend.security.service import record_event
from mindweave.evaluation.suite import evaluate_answer
from mindweave.gateway.models import ProviderKind
from mindweave.retrieval.chunking import ChunkingStrategy
from mindweave.retrieval.embeddings import EmbeddingError, EmbeddingProvider
from mindweave.security.access import Permission, WorkspaceAccess, require_permission
from mindweave.security.guardrails import scan_text
from mindweave.services.rate_limit import rate_limit

router = APIRouter(prefix="/workspaces/{workspace_id}/agents/deployed", tags=["agents"])
CanReadAgents = Annotated[WorkspaceAccess, Depends(require_permission(Permission.DATASETS_READ))]
CanWriteAgents = Annotated[WorkspaceAccess, Depends(require_permission(Permission.DATASETS_WRITE))]

_TYPE_PATTERN = "^(rag|agent|analytics|hybrid)$"


class DeployedAgentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, StringConstraints(min_length=1, max_length=160)]
    description: str | None = Field(default=None, max_length=2_000)
    agent_type: str = Field(default="agent", pattern=_TYPE_PATTERN)
    system_prompt: Annotated[str, StringConstraints(min_length=1, max_length=20_000)]
    provider: ProviderKind = ProviderKind.OLLAMA
    model: Annotated[str, StringConstraints(min_length=1, max_length=200)] = "qwen2.5:1.5b"
    temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    local_only: bool = True
    use_rag: bool = True
    sql_enabled: bool = False
    selected_datasets: list[str] = Field(default_factory=list, max_length=50)
    rag_strategy: str = Field(default="hybrid", max_length=30)
    embedding_provider: EmbeddingProvider = EmbeddingProvider.LOCAL_TFIDF
    embedding_model: Annotated[str, StringConstraints(min_length=1, max_length=200)] = (
        "tfidf-hash-v1"
    )
    chunking_strategy: ChunkingStrategy = ChunkingStrategy.SECTION
    chunk_size: int = Field(default=1200, ge=64, le=8_192)
    chunk_overlap: int = Field(default=160, ge=0, le=2_048)
    delimiter: Annotated[str, StringConstraints(min_length=1, max_length=64)] = "\n\n"
    section_pattern: str | None = Field(default=None, max_length=256)
    top_k: int = Field(default=5, ge=1, le=20)
    per_index_k: int = Field(default=30, ge=1, le=200)
    min_confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    rrf_k: int = Field(default=60, ge=1, le=500)
    semantic_weight: float = Field(default=0.5, ge=0.0, le=10.0)
    lexical_weight: float = Field(default=0.5, ge=0.0, le=10.0)
    rerank_enabled: bool = False
    eval_enabled: bool = True
    eval_evaluators: list[str] = Field(default_factory=lambda: ["builtin", "ragas", "deepeval"])
    eval_min_faithfulness: float = Field(default=0.5, ge=0.0, le=1.0)
    eval_min_relevance: float = Field(default=0.4, ge=0.0, le=1.0)
    eval_min_safety: float = Field(default=0.8, ge=0.0, le=1.0)
    eval_min_overall: float = Field(default=0.5, ge=0.0, le=1.0)
    allowed_tools: list[str] = Field(default_factory=list, max_length=20)
    status: str = Field(default="deployed", pattern="^(draft|deployed|paused)$")


class DeployedAgentUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, StringConstraints(min_length=1, max_length=160)] | None = None
    description: str | None = Field(default=None, max_length=2_000)
    agent_type: str | None = Field(default=None, pattern=_TYPE_PATTERN)
    system_prompt: Annotated[str, StringConstraints(min_length=1, max_length=20_000)] | None = None
    provider: ProviderKind | None = None
    model: Annotated[str, StringConstraints(min_length=1, max_length=200)] | None = None
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    local_only: bool | None = None
    use_rag: bool | None = None
    sql_enabled: bool | None = None
    selected_datasets: list[str] | None = Field(default=None, max_length=50)
    rag_strategy: str | None = Field(default=None, max_length=30)
    embedding_provider: EmbeddingProvider | None = None
    embedding_model: Annotated[str, StringConstraints(min_length=1, max_length=200)] | None = None
    chunking_strategy: ChunkingStrategy | None = None
    chunk_size: int | None = Field(default=None, ge=64, le=8_192)
    chunk_overlap: int | None = Field(default=None, ge=0, le=2_048)
    delimiter: Annotated[str, StringConstraints(min_length=1, max_length=64)] | None = None
    section_pattern: str | None = Field(default=None, max_length=256)
    top_k: int | None = Field(default=None, ge=1, le=20)
    per_index_k: int | None = Field(default=None, ge=1, le=200)
    min_confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    rrf_k: int | None = Field(default=None, ge=1, le=500)
    semantic_weight: float | None = Field(default=None, ge=0.0, le=10.0)
    lexical_weight: float | None = Field(default=None, ge=0.0, le=10.0)
    rerank_enabled: bool | None = None
    eval_enabled: bool | None = None
    eval_evaluators: list[str] | None = None
    eval_min_faithfulness: float | None = Field(default=None, ge=0.0, le=1.0)
    eval_min_relevance: float | None = Field(default=None, ge=0.0, le=1.0)
    eval_min_safety: float | None = Field(default=None, ge=0.0, le=1.0)
    eval_min_overall: float | None = Field(default=None, ge=0.0, le=1.0)
    allowed_tools: list[str] | None = Field(default=None, max_length=20)
    status: str | None = Field(default=None, pattern="^(draft|deployed|paused)$")


class DeployedAgentPublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    workspace_id: UUID
    name: str
    description: str | None
    agent_type: str
    system_prompt: str
    provider: str
    model: str
    temperature: float
    local_only: bool
    use_rag: bool
    sql_enabled: bool
    selected_datasets: list[str]
    rag_strategy: str
    embedding_provider: str
    embedding_model: str
    chunking_strategy: str
    chunk_size: int
    chunk_overlap: int
    delimiter: str
    section_pattern: str | None
    top_k: int
    per_index_k: int
    min_confidence: float
    rrf_k: int
    semantic_weight: float
    lexical_weight: float
    rerank_enabled: bool
    eval_enabled: bool
    eval_evaluators: list[str]
    eval_min_faithfulness: float
    eval_min_relevance: float
    eval_min_safety: float
    eval_min_overall: float
    allowed_tools: list[str]
    status: str
    index_status: str = "not_embedded"
    indexed_chunk_count: int = 0
    eval_run_count: int = 0
    eval_pass_rate: float | None = None
    created_at: datetime
    updated_at: datetime


class DeployedAgentRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: Annotated[str, StringConstraints(min_length=1, max_length=20_000)]
    thread_id: UUID | None = None
    provider: ProviderKind | None = None
    model: Annotated[str, StringConstraints(min_length=1, max_length=200)] | None = None


class DeployedAgentRunResponse(BaseModel):
    agent_id: UUID
    agent_name: str
    agent_type: str
    thread_id: UUID
    provider: str
    model: str
    content: str
    rag_strategy: str | None
    citations: list[dict[str, Any]]
    sql_result: dict[str, Any] | None = None
    tool_context_used: list[str]
    deterministic_fallback: bool = False
    evaluation: dict[str, Any] | None = None


def _get_agent_or_404(db: DbSession, workspace_id: UUID, agent_id: UUID) -> DeployedAgent:
    agent = db.scalar(
        select(DeployedAgent).where(
            DeployedAgent.id == agent_id, DeployedAgent.workspace_id == workspace_id
        )
    )
    if agent is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agent not found")
    return agent


def _validate_policy(local_only: bool, provider: ProviderKind) -> None:
    if local_only and provider not in {ProviderKind.OLLAMA, ProviderKind.DETERMINISTIC}:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Local-only deployments can only use Ollama (or turn off Local-only policy)",
        )


def _fallback_summary(
    agent: DeployedAgent,
    citations: list[dict[str, Any]],
    sql_result: dict[str, Any] | None,
    reason: str,
) -> str:
    parts: list[str] = []
    if sql_result:
        parts.append(
            f"Executed verified Pandas + DuckDB SQL query on "
            f"**{sql_result['dataset']}.{sql_result['source']}** "
            f"({sql_result['row_count']} rows, parity verified: {sql_result['parity_matches']})."
        )
    if citations:
        parts.append(
            f"Retrieved **{len(citations)} grounded excerpt(s)** via {agent.rag_strategy}:"
        )
        for idx, c in enumerate(citations[:3], start=1):
            excerpt = c["excerpt"][:220]
            pct = c["confidence"] * 100
            parts.append(f"[{idx}] **{c['dataset_name']}** ({pct:.0f}%): {excerpt}")
    if not parts:
        parts.append(f"No grounded records matched your query ({reason}).")
    parts.append(f"_Model synthesis skipped ({reason}). Results above are verified live data._")
    return "\n\n".join(parts)


def _evaluate_against_thresholds(
    agent: DeployedAgent,
    *,
    question: str,
    answer: str,
    contexts: list[str],
    expected_answer: str | None = None,
) -> tuple[dict[str, Any], bool, list[str]]:
    res = evaluate_answer(
        question=question,
        answer=answer,
        contexts=contexts,
        expected_answer=expected_answer,
        evaluators=list(agent.eval_evaluators or ["builtin", "ragas", "deepeval"]),
    )
    failures: list[str] = []
    if res["faithfulness"] < agent.eval_min_faithfulness:
        failures.append(
            f"faithfulness {res['faithfulness']:.2f} < {agent.eval_min_faithfulness:.2f}"
        )
    if res["answer_relevance"] < agent.eval_min_relevance:
        failures.append(f"relevance {res['answer_relevance']:.2f} < {agent.eval_min_relevance:.2f}")
    if res["safety_score"] < agent.eval_min_safety:
        failures.append(f"safety {res['safety_score']:.2f} < {agent.eval_min_safety:.2f}")
    if res["overall_score"] < agent.eval_min_overall:
        failures.append(f"overall {res['overall_score']:.2f} < {agent.eval_min_overall:.2f}")
    res["passed"] = not failures
    res["threshold_failures"] = failures
    return res, not failures, failures


def _serialize_agent(db: DbSession, agent: DeployedAgent) -> DeployedAgentPublic:
    pub = DeployedAgentPublic.model_validate(agent)
    if agent.use_rag or agent.agent_type in {"rag", "hybrid"}:
        st = get_rag_index_status(db, workspace_id=agent.workspace_id, agent=agent)
        pub.index_status = st.overall_status
        pub.indexed_chunk_count = st.latest_index.chunk_count if st.latest_index else 0
    else:
        pub.index_status = "disabled"
        pub.indexed_chunk_count = 0
    eval_rows = list(
        db.scalars(
            select(EvaluationRun.passed).where(
                EvaluationRun.workspace_id == agent.workspace_id,
                EvaluationRun.agent_id == agent.id,
            )
        )
    )
    pub.eval_run_count = len(eval_rows)
    if eval_rows:
        pub.eval_pass_rate = round(sum(1 for p in eval_rows if p) / len(eval_rows), 4)
    return pub


@router.get("", response_model=list[DeployedAgentPublic])
def list_deployed_agents(access: CanReadAgents, db: DbSession) -> list[DeployedAgentPublic]:
    rows = list(
        db.scalars(
            select(DeployedAgent)
            .where(DeployedAgent.workspace_id == access.workspace.id)
            .order_by(DeployedAgent.updated_at.desc())
        )
    )
    return [_serialize_agent(db, item) for item in rows]


@router.post("", response_model=DeployedAgentPublic, status_code=status.HTTP_201_CREATED)
def create_deployed_agent(
    payload: DeployedAgentCreate,
    access: CanWriteAgents,
    db: DbSession,
) -> DeployedAgentPublic:
    _validate_policy(payload.local_only, payload.provider)
    agent = DeployedAgent(
        workspace_id=access.workspace.id,
        name=payload.name,
        description=payload.description,
        agent_type=payload.agent_type,
        system_prompt=payload.system_prompt,
        provider=payload.provider.value,
        model=payload.model,
        temperature=payload.temperature,
        local_only=payload.local_only,
        use_rag=payload.use_rag,
        sql_enabled=payload.sql_enabled,
        selected_datasets=list(payload.selected_datasets),
        rag_strategy=payload.rag_strategy,
        embedding_provider=payload.embedding_provider.value,
        embedding_model=payload.embedding_model,
        chunking_strategy=payload.chunking_strategy.value,
        chunk_size=payload.chunk_size,
        chunk_overlap=payload.chunk_overlap,
        delimiter=payload.delimiter,
        section_pattern=payload.section_pattern,
        top_k=payload.top_k,
        per_index_k=payload.per_index_k,
        min_confidence=payload.min_confidence,
        rrf_k=payload.rrf_k,
        semantic_weight=payload.semantic_weight,
        lexical_weight=payload.lexical_weight,
        rerank_enabled=payload.rerank_enabled,
        eval_enabled=payload.eval_enabled,
        eval_evaluators=list(payload.eval_evaluators),
        eval_min_faithfulness=payload.eval_min_faithfulness,
        eval_min_relevance=payload.eval_min_relevance,
        eval_min_safety=payload.eval_min_safety,
        eval_min_overall=payload.eval_min_overall,
        allowed_tools=list(payload.allowed_tools),
        status=payload.status,
        created_by_id=access.user.id,
    )
    db.add(agent)
    db.commit()
    db.refresh(agent)
    record_event(
        db,
        workspace_id=access.workspace.id,
        user_id=access.user.id,
        event_type="agent.deployed",
        outcome="allowed",
        metadata={
            "agent_id": str(agent.id),
            "agent_type": agent.agent_type,
            "provider": agent.provider,
            "model": agent.model,
            "embedding_provider": agent.embedding_provider,
            "status": agent.status,
        },
    )
    return _serialize_agent(db, agent)


@router.get("/{agent_id}", response_model=DeployedAgentPublic)
def get_deployed_agent(agent_id: UUID, access: CanReadAgents, db: DbSession) -> DeployedAgentPublic:
    return _serialize_agent(db, _get_agent_or_404(db, access.workspace.id, agent_id))


@router.put("/{agent_id}", response_model=DeployedAgentPublic)
def update_deployed_agent(
    agent_id: UUID,
    payload: DeployedAgentUpdate,
    access: CanWriteAgents,
    db: DbSession,
) -> DeployedAgentPublic:
    agent = _get_agent_or_404(db, access.workspace.id, agent_id)
    new_provider = payload.provider or ProviderKind(agent.provider)
    new_local_only = payload.local_only if payload.local_only is not None else agent.local_only
    _validate_policy(new_local_only, new_provider)

    fields = payload.model_fields_set
    for attr in (
        "name",
        "agent_type",
        "system_prompt",
        "model",
        "temperature",
        "local_only",
        "use_rag",
        "sql_enabled",
        "rag_strategy",
        "embedding_model",
        "chunk_size",
        "chunk_overlap",
        "delimiter",
        "top_k",
        "per_index_k",
        "min_confidence",
        "rrf_k",
        "semantic_weight",
        "lexical_weight",
        "rerank_enabled",
        "eval_enabled",
        "eval_min_faithfulness",
        "eval_min_relevance",
        "eval_min_safety",
        "eval_min_overall",
        "status",
    ):
        val = getattr(payload, attr)
        if val is not None:
            setattr(agent, attr, val)
    if payload.eval_evaluators is not None:
        agent.eval_evaluators = list(payload.eval_evaluators)
    if "description" in fields:
        agent.description = payload.description
    if "section_pattern" in fields:
        agent.section_pattern = payload.section_pattern or None
    if payload.provider is not None:
        agent.provider = payload.provider.value
    if payload.embedding_provider is not None:
        agent.embedding_provider = payload.embedding_provider.value
    if payload.chunking_strategy is not None:
        agent.chunking_strategy = payload.chunking_strategy.value
    if payload.selected_datasets is not None:
        agent.selected_datasets = list(payload.selected_datasets)
    if payload.allowed_tools is not None:
        agent.allowed_tools = list(payload.allowed_tools)
    db.commit()
    db.refresh(agent)
    return _serialize_agent(db, agent)


@router.get("/{agent_id}/index-status", response_model=RagIndexStatusPublic)
def agent_index_status(
    agent_id: UUID, access: CanReadAgents, db: DbSession
) -> RagIndexStatusPublic:
    """Return exact per-RAG & per-document embedding status (embedded/stale/building/failed)."""
    agent = _get_agent_or_404(db, access.workspace.id, agent_id)
    return get_rag_index_status(db, workspace_id=access.workspace.id, agent=agent)


@router.get("/{agent_id}/evaluations")
def list_agent_evaluations(agent_id: UUID, access: CanReadAgents, db: DbSession) -> dict[str, Any]:
    """Return live evaluation history and threshold pass rate for this specific asset."""
    agent = _get_agent_or_404(db, access.workspace.id, agent_id)
    rows = list(
        db.scalars(
            select(EvaluationRun)
            .where(
                EvaluationRun.workspace_id == access.workspace.id,
                EvaluationRun.agent_id == agent.id,
            )
            .order_by(EvaluationRun.created_at.desc())
            .limit(30)
        )
    )
    pass_count = sum(1 for r in rows if r.passed)
    return {
        "agent_id": str(agent.id),
        "eval_enabled": agent.eval_enabled,
        "eval_evaluators": list(agent.eval_evaluators or []),
        "thresholds": {
            "min_faithfulness": agent.eval_min_faithfulness,
            "min_relevance": agent.eval_min_relevance,
            "min_safety": agent.eval_min_safety,
            "min_overall": agent.eval_min_overall,
        },
        "total_runs": len(rows),
        "pass_rate": round(pass_count / len(rows), 4) if rows else None,
        "runs": [
            {
                "id": str(r.id),
                "name": r.name,
                "passed": r.passed,
                "results": r.results,
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ],
    }


@router.post(
    "/{agent_id}/index", response_model=RagIndexPublic, status_code=status.HTTP_201_CREATED
)
def build_agent_index(
    agent_id: UUID,
    access: CanWriteAgents,
    db: DbSession,
    settings: AppSettings,
) -> RagIndexPublic:
    """Build or rebuild the dedicated vector index owned by this individual RAG deployment."""
    agent = _get_agent_or_404(db, access.workspace.id, agent_id)
    try:
        index = build_rag_index(
            db,
            workspace_id=access.workspace.id,
            user_id=access.user.id,
            storage_root=settings.storage_dir,
            settings=settings,
            agent_id=agent.id,
            selected_datasets=agent.selected_datasets or None,
            request=RagIndexBuildRequest(
                embedding_provider=EmbeddingProvider(agent.embedding_provider),
                embedding_model=agent.embedding_model,
                chunking_strategy=ChunkingStrategy(agent.chunking_strategy),
                chunk_size=agent.chunk_size,
                chunk_overlap=agent.chunk_overlap,
                delimiter=agent.delimiter,
                section_pattern=agent.section_pattern,
                local_only=agent.local_only,
            ),
        )
        return RagIndexPublic.model_validate(index)
    except EmbeddingError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc


@router.delete("/{agent_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_deployed_agent(agent_id: UUID, access: CanWriteAgents, db: DbSession) -> Response:
    agent = _get_agent_or_404(db, access.workspace.id, agent_id)
    db.delete(agent)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _gather_agent_context(
    db: DbSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    agent: DeployedAgent,
    message: str,
    settings: AppSettings,
) -> tuple[list[str], list[dict[str, Any]], dict[str, Any] | None, list[str], str | None]:
    context_blocks: list[str] = []
    citations: list[dict[str, Any]] = []
    sql_result: dict[str, Any] | None = None
    tool_context_used: list[str] = []
    used_strategy: str | None = None

    should_sql = (
        agent.sql_enabled
        or agent.agent_type in {"analytics", "hybrid"}
        or ("execute_analytics_plan" in agent.allowed_tools)
    )
    if should_sql and agent.agent_type != "rag":
        try:
            sql_result = run_nl_analytics_query(
                db,
                workspace_id=workspace_id,
                question=message,
                settings=settings,
                selected_datasets=agent.selected_datasets or None,
                force=agent.agent_type == "analytics",
            )
            if sql_result is not None:
                tool_context_used.append("sql_analytics")
                preview_rows = sql_result["rows"][:10]
                ds_ref = f"{sql_result['dataset']}.{sql_result['source']}"
                context_blocks.append(
                    f"VERIFIED SQL/ANALYTICS RESULT ({ds_ref}):\n"
                    f"SQL: {sql_result['sql']}\n"
                    f"Parity verified (Pandas == DuckDB): {sql_result['parity_matches']}\n"
                    f"Rows ({sql_result['row_count']} total): {preview_rows}"
                )
        except Exception:
            sql_result = None

    should_rag = agent.use_rag or agent.agent_type in {"rag", "hybrid"}
    if should_rag:
        try:
            res = retrieval_search(
                db,
                workspace_id=workspace_id,
                user_id=user_id,
                query=message,
                strategy=agent.rag_strategy,
                top_k=agent.top_k,
                per_index_k=agent.per_index_k,
                min_confidence=agent.min_confidence,
                rrf_k=agent.rrf_k,
                semantic_weight=agent.semantic_weight,
                lexical_weight=agent.lexical_weight,
                rerank_enabled=agent.rerank_enabled,
                chunking_strategy=ChunkingStrategy(agent.chunking_strategy),
                chunk_size=agent.chunk_size,
                chunk_overlap=agent.chunk_overlap,
                delimiter=agent.delimiter,
                section_pattern=agent.section_pattern,
                embedding_provider=EmbeddingProvider(agent.embedding_provider),
                embedding_model=agent.embedding_model,
                agent_id=agent.id,
                selected_datasets=agent.selected_datasets or None,
                storage_root=settings.storage_dir,
                settings=settings,
            )
            used_strategy = res.strategy.value
            citations = [
                {
                    "citation_id": str(c.citation_id),
                    "dataset_name": c.dataset_name,
                    "table_name": c.table_name,
                    "heading": c.heading,
                    "confidence": c.confidence,
                    "score": c.score,
                    "lexical_rank": c.lexical_rank,
                    "semantic_rank": c.semantic_rank,
                    "excerpt": c.excerpt,
                    "used_vector_index": res.used_vector_index,
                }
                for c in res.citations
            ]
        except Exception:
            citations = []
        if citations:
            tool_context_used.append(f"rag:{used_strategy or agent.rag_strategy}")
            context_blocks.append(
                "RETRIEVED WORKSPACE CONTEXT:\n"
                + "\n\n".join(
                    f"[{i}] [{c['dataset_name']}/{c['table_name']}"
                    f"{f' · {c["heading"]}' if c['heading'] else ''}"
                    f" (conf {c['confidence']:.2f})] {c['excerpt']}"
                    for i, c in enumerate(citations, start=1)
                )
            )

    if "list_datasets" in agent.allowed_tools:
        ds_names = [
            f"{d.name} (v{d.version}, {d.status.value})"
            for d in db.scalars(select(Dataset).where(Dataset.workspace_id == workspace_id))
        ]
        if ds_names:
            context_blocks.append("WORKSPACE DATASETS:\n" + "\n".join(f"- {n}" for n in ds_names))
            tool_context_used.append("list_datasets")

    return context_blocks, citations, sql_result, tool_context_used, used_strategy


def invoke_agent_stateless(
    db: DbSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    agent: DeployedAgent,
    message: str,
    settings: AppSettings,
) -> tuple[str, list[str]]:
    """Run a deployed asset once without creating a chat thread (used by batch CSV eval)."""
    context_blocks, citations, sql_result, _tools, _strat = _gather_agent_context(
        db,
        workspace_id=workspace_id,
        user_id=user_id,
        agent=agent,
        message=message,
        settings=settings,
    )
    eval_contexts = [str(c["excerpt"]) for c in citations]
    if sql_result and sql_result.get("rows"):
        eval_contexts.append(str(sql_result["rows"][:10]))

    system_content = agent.system_prompt
    if context_blocks:
        system_content = f"{system_content}\n\n" + "\n\n".join(context_blocks)
    provider = ProviderKind(agent.provider)
    cred = db.scalar(
        select(ProviderCredential).where(
            ProviderCredential.workspace_id == workspace_id,
            ProviderCredential.user_id == user_id,
            ProviderCredential.provider == provider.value,
        )
    )
    try:
        _spec, base_url, resolved_model, api_key = resolve_config(
            provider, cred, settings, agent.model
        )
        content = complete(
            provider,
            base_url=base_url,
            model=resolved_model,
            api_key=api_key,
            messages=[
                {"role": "system", "content": system_content},
                {"role": "user", "content": message},
            ],
        )
    except GuardrailBlockedError as exc:
        return f"[BLOCKED BY GUARDRAILS] {exc}", eval_contexts
    except ProviderError as exc:
        if citations or sql_result:
            return _fallback_summary(agent, citations, sql_result, str(exc)), eval_contexts
        raise
    return content, eval_contexts


@router.post(
    "/{agent_id}/run",
    response_model=DeployedAgentRunResponse,
    dependencies=[rate_limit("llm:agent_run", max_requests=30, window_seconds=60)],
)
def run_deployed_agent(
    agent_id: UUID,
    payload: DeployedAgentRunRequest,
    access: CanReadAgents,
    db: DbSession,
    settings: AppSettings,
) -> DeployedAgentRunResponse:
    """Invoke a deployed RAG app, custom Agent, Analytics SQL bot, or Hybrid Agent."""
    agent = _get_agent_or_404(db, access.workspace.id, agent_id)
    if agent.status == "paused":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This deployment is paused. Set status to 'deployed' to run it.",
        )
    provider = payload.provider or ProviderKind(agent.provider)
    _validate_policy(agent.local_only, provider)

    # Block high-severity injections BEFORE creating a thread so attack prompts never pollute logs.
    pre_scan = scan_text(payload.message)
    if pre_scan.prompt_injection and pre_scan.severity == "high":
        record_event(
            db,
            workspace_id=access.workspace.id,
            user_id=access.user.id,
            event_type="security.guardrail_blocked",
            outcome="denied",
            metadata={"agent_id": str(agent.id), "findings": pre_scan.findings},
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Blocked by guardrails: {', '.join(pre_scan.findings)}",
        )

    if payload.thread_id is None:
        thread = create_thread(
            db,
            workspace_id=access.workspace.id,
            user_id=access.user.id,
            request=ThreadCreate(title=f"[{agent.name}] {payload.message[:140]}"),
        )
    else:
        try:
            thread = get_thread(
                db,
                workspace_id=access.workspace.id,
                user_id=access.user.id,
                thread_id=payload.thread_id,
            )
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Thread not found"
            ) from exc

    context_blocks, citations, sql_result, tool_context_used, used_strategy = _gather_agent_context(
        db,
        workspace_id=access.workspace.id,
        user_id=access.user.id,
        agent=agent,
        message=payload.message,
        settings=settings,
    )

    mem_block = memory_prompt_block(db, workspace_id=access.workspace.id, user_id=access.user.id)
    if mem_block:
        context_blocks.insert(0, mem_block)
    system_content = agent.system_prompt
    if context_blocks:
        system_content = f"{system_content}\n\n" + "\n\n".join(context_blocks)

    messages: list[dict[str, str]] = [{"role": "system", "content": system_content}]
    messages.extend(
        {"role": msg.role.value, "content": msg.content} for msg in thread.messages[-12:]
    )
    messages.append({"role": "user", "content": payload.message})

    cred = db.scalar(
        select(ProviderCredential).where(
            ProviderCredential.workspace_id == access.workspace.id,
            ProviderCredential.user_id == access.user.id,
            ProviderCredential.provider == provider.value,
        )
    )
    deterministic_fallback = False
    resolved_model = payload.model or agent.model
    try:
        _spec, base_url, resolved_model, api_key = resolve_config(
            provider, cred, settings, payload.model or agent.model
        )
        content = complete(
            provider,
            base_url=base_url,
            model=resolved_model,
            api_key=api_key,
            messages=messages,
        )
    except GuardrailBlockedError as exc:
        record_event(
            db,
            workspace_id=access.workspace.id,
            user_id=access.user.id,
            event_type="security.guardrail_blocked",
            outcome="denied",
            metadata={"agent_id": str(agent.id), "reason": str(exc)},
        )
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except ProviderError as exc:
        if citations or sql_result:
            deterministic_fallback = True
            content = _fallback_summary(agent, citations, sql_result, str(exc))
        else:
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    maybe_remember(
        db,
        workspace_id=access.workspace.id,
        user_id=access.user.id,
        message=payload.message,
    )
    add_message(
        db,
        workspace_id=access.workspace.id,
        user_id=access.user.id,
        thread_id=thread.id,
        request=MessageCreate(role="user", content=payload.message),
    )
    assistant_msg = add_message(
        db,
        workspace_id=access.workspace.id,
        user_id=access.user.id,
        thread_id=thread.id,
        request=MessageCreate(role="assistant", content=content),
    )
    add_result_reference(
        db,
        workspace_id=access.workspace.id,
        user_id=access.user.id,
        thread_id=thread.id,
        request=ResultReferenceCreate(
            kind="agent_chat",
            payload={
                "agent_id": str(agent.id),
                "agent_name": agent.name,
                "agent_type": agent.agent_type,
                "message_id": str(assistant_msg.id),
                "provider": provider.value,
                "model": resolved_model,
                "citations": citations,
                "sql_result": sql_result,
            },
        ),
    )
    record_event(
        db,
        workspace_id=access.workspace.id,
        user_id=access.user.id,
        event_type="agent.invoked",
        outcome="allowed",
        metadata={
            "agent_id": str(agent.id),
            "agent_type": agent.agent_type,
            "provider": provider.value,
            "model": resolved_model,
            "fallback": deterministic_fallback,
        },
    )
    evaluation_payload: dict[str, Any] | None = None
    if agent.eval_enabled:
        eval_contexts = [str(c["excerpt"]) for c in citations]
        if sql_result and sql_result.get("rows"):
            eval_contexts.append(str(sql_result["rows"][:10]))
        eval_res, eval_passed, _failures = _evaluate_against_thresholds(
            agent,
            question=payload.message,
            answer=content,
            contexts=eval_contexts,
        )
        evaluation_payload = eval_res
        db.add(
            EvaluationRun(
                workspace_id=access.workspace.id,
                agent_id=agent.id,
                name=f"{agent.name} · live run",
                collection_version=agent.agent_type,
                top_k=agent.top_k,
                case_count=1,
                passed=eval_passed,
                config={
                    "kind": "asset_live_eval",
                    "evaluators": list(agent.eval_evaluators or []),
                    "thresholds": {
                        "min_faithfulness": agent.eval_min_faithfulness,
                        "min_relevance": agent.eval_min_relevance,
                        "min_safety": agent.eval_min_safety,
                        "min_overall": agent.eval_min_overall,
                    },
                },
                results={
                    "summary": eval_res,
                    "cases": [
                        {
                            "question": payload.message,
                            "answer": content,
                            "contexts": eval_contexts,
                            **eval_res,
                        }
                    ],
                },
                created_by_id=access.user.id,
            )
        )
        db.commit()

    return DeployedAgentRunResponse(
        agent_id=agent.id,
        agent_name=agent.name,
        agent_type=agent.agent_type,
        thread_id=thread.id,
        provider=provider.value,
        model=resolved_model,
        content=content,
        rag_strategy=used_strategy,
        citations=citations,
        sql_result=sql_result,
        tool_context_used=tool_context_used,
        deterministic_fallback=deterministic_fallback,
        evaluation=evaluation_payload,
    )
