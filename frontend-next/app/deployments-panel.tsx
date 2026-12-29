"use client";

import { FormEvent, useEffect, useState } from "react";
import { api, Dataset } from "../lib/api";
import { canWrite } from "../lib/rbac";
import { EvalRunDetails, EvalRunRecord } from "./eval-details";
import { ModelPicker } from "./model-picker";

export type DeploymentType = "rag" | "agent" | "analytics" | "hybrid";

export type Deployment = {
  id: string;
  name: string;
  description: string | null;
  agent_type: DeploymentType;
  system_prompt: string;
  provider: string;
  model: string;
  temperature: number;
  local_only: boolean;
  use_rag: boolean;
  sql_enabled: boolean;
  selected_datasets: string[];
  rag_strategy: string;
  embedding_provider: string;
  embedding_model: string;
  chunking_strategy: "section" | "page" | "delimiter" | "fixed";
  chunk_size: number;
  chunk_overlap: number;
  delimiter: string;
  section_pattern: string | null;
  top_k: number;
  per_index_k: number;
  min_confidence: number;
  rrf_k: number;
  semantic_weight: number;
  lexical_weight: number;
  rerank_enabled: boolean;
  eval_enabled: boolean;
  eval_evaluators: string[];
  eval_min_faithfulness: number;
  eval_min_relevance: number;
  eval_min_safety: number;
  eval_min_overall: number;
  allowed_tools: string[];
  status: "draft" | "deployed" | "paused";
  index_status?: string;
  indexed_chunk_count?: number;
  eval_run_count?: number;
  eval_pass_rate?: number | null;
};

type DocEmbedStatus = {
  dataset_id: string;
  dataset_name: string;
  current_version: number;
  has_text_columns: boolean;
  status: "embedded" | "stale" | "building" | "failed" | "not_embedded" | "tabular_only";
  indexed_version: number | null;
  chunk_count: number;
  embedding_provider: string | null;
  embedding_model: string | null;
  chunking_strategy: string | null;
  error: string | null;
};

type IndexStatusPayload = {
  agent_id: string;
  overall_status: string;
  embedding_provider: string;
  embedding_model: string;
  chunking_strategy: string;
  chunk_size: number;
  chunk_overlap: number;
  latest_index: { chunk_count: number; embedding_dim: number; duration_ms: number; error: string | null } | null;
  documents: DocEmbedStatus[];
};

const EMBED_BADGE_MAP: Record<string, { label: string; cls: string }> = {
  embedded: { label: "EMBEDDED", cls: "" },
  stale: { label: "STALE · REBUILD", cls: "needs_review" },
  building: { label: "IN PROGRESS…", cls: "needs_review" },
  not_embedded: { label: "NOT EMBEDDED", cls: "draft" },
  failed: { label: "FAILED", cls: "failed" },
  empty: { label: "NO TEXT DOCS", cls: "not-configured" },
  tabular_only: { label: "TABULAR / SQL", cls: "not-configured" },
  disabled: { label: "RAG OFF", cls: "not-configured" },
};

type SqlResult = {
  dataset: string;
  source: string;
  source_version: number;
  sql: string;
  columns: string[];
  rows: Record<string, unknown>[];
  row_count: number;
  parity_matches: boolean;
  duration_ms: number;
};

type CitationItem = {
  citation_id: string;
  dataset_name: string;
  table_name: string;
  heading: string | null;
  confidence: number;
  score: number;
  lexical_rank?: number | null;
  semantic_rank?: number | null;
  excerpt: string;
};

type EvalSummary = {
  passed?: boolean;
  overall_score: number;
  faithfulness: number;
  answer_relevance: number;
  safety_score: number;
  threshold_failures?: string[];
};

type AgentEvalHistory = {
  agent_id: string;
  eval_enabled: boolean;
  eval_evaluators: string[];
  thresholds: {
    min_faithfulness: number;
    min_relevance: number;
    min_safety: number;
    min_overall: number;
  };
  total_runs: number;
  pass_rate: number | null;
  runs: EvalRunRecord[];
};

type ChatTurn = {
  role: "user" | "assistant";
  content: string;
  citations?: CitationItem[];
  sqlResult?: SqlResult | null;
  evaluation?: EvalSummary | null;
  meta?: string;
  fallback?: boolean;
};

const ALL_TOOLS = [
  "list_datasets",
  "get_schema",
  "list_relationships",
  "retrieval_search",
  "execute_analytics_plan",
];

const BLUEPRINTS: Record<
  DeploymentType,
  {
    label: string;
    short: string;
    icon: string;
    color: string;
    bg: string;
    description: string;
    defaultPrompt: string;
    defaults: Partial<Deployment>;
    sampleQueries: string[];
  }
> = {
  rag: {
    label: "RAG App",
    short: "RAG",
    icon: "◇",
    color: "var(--teal)",
    bg: "var(--teal-soft)",
    description: "Deploy a grounded document search & Q&A chat over selected Word, PDF & Markdown sources.",
    defaultPrompt:
      "You are a grounded RAG assistant. Answer strictly from retrieved excerpts and cite bracketed numbers like [1]. State clearly when evidence is missing.",
    defaults: {
      use_rag: true,
      sql_enabled: false,
      rag_strategy: "hybrid",
      top_k: 5,
      min_confidence: 0.05,
      rrf_k: 60,
      allowed_tools: ["retrieval_search"],
    },
    sampleQueries: [
      "What is the vendor spend approval threshold?",
      "How do we recover from Error E402?",
      "What is the customer refund SLA policy?",
    ],
  },
  agent: {
    label: "Custom Agent",
    short: "Agent",
    icon: "◉",
    color: "var(--primary)",
    bg: "var(--primary-soft)",
    description: "Deploy a custom AI agent with tailored system prompt, model, temperature, and guardrails.",
    defaultPrompt:
      "You are a focused enterprise AI assistant. Be accurate, concise, and transparent about assumptions.",
    defaults: {
      use_rag: false,
      sql_enabled: false,
      rag_strategy: "hybrid",
      top_k: 5,
      min_confidence: 0.05,
      rrf_k: 60,
      allowed_tools: ["list_datasets"],
    },
    sampleQueries: [
      "Draft an executive summary checklist for vendor renewals.",
      "List key security controls for local-only AI deployments.",
    ],
  },
  analytics: {
    label: "Analytics & SQL Bot",
    short: "SQL Bot",
    icon: "△",
    color: "var(--indigo)",
    bg: "var(--indigo-soft)",
    description: "Deploy a verified SQL/Excel bot running live Pandas + DuckDB SQL parity queries.",
    defaultPrompt:
      "You are a precise SQL & Analytics Bot. Explain ONLY the exact numbers returned by the verified Pandas + DuckDB SQL table. Never fabricate figures.",
    defaults: {
      use_rag: false,
      sql_enabled: true,
      rag_strategy: "exact_field",
      top_k: 5,
      min_confidence: 0.0,
      rrf_k: 60,
      allowed_tools: ["get_schema", "execute_analytics_plan"],
    },
    sampleQueries: [
      "Total amount by department in vendor_spend",
      "Average annual_salary by department_id",
      "Show top 5 vendor_spend",
    ],
  },
  hybrid: {
    label: "RAG + SQL + Tools Agent",
    short: "Hybrid",
    icon: "✦",
    color: "var(--violet)",
    bg: "var(--violet-soft)",
    description: "Full multi-tool copilot combining Hybrid RAG citations, DuckDB SQL tables, and schema tools.",
    defaultPrompt:
      "You are MindWeave Copilot with both RAG document retrieval and verified SQL/Excel analytics tools. Separate exact SQL numbers from policy citations.",
    defaults: {
      use_rag: true,
      sql_enabled: true,
      rag_strategy: "hybrid",
      top_k: 5,
      min_confidence: 0.05,
      rrf_k: 60,
      allowed_tools: ALL_TOOLS,
    },
    sampleQueries: [
      "Total vendor spend by department and what policy applies above 10000?",
      "Which vendor is in review status and what is our spend?",
      "Average salary by department and local-only policy rules",
    ],
  },
};

export function DeploymentsPanel({
  token,
  workspaceId,
  datasets,
  role,
  initialType,
  initialMode = "catalog",
}: {
  token: string;
  workspaceId: string;
  datasets: Dataset[];
  role?: string;
  initialType?: DeploymentType;
  initialMode?: "catalog" | "create";
}) {
  const allowWrite = canWrite(role);
  const root = `/workspaces/${workspaceId}/agents/deployed`;
  const [deployments, setDeployments] = useState<Deployment[]>([]);
  const [filter, setFilter] = useState<"all" | DeploymentType>("all");
  const [view, setView] = useState<"catalog" | "create" | "playground">(initialMode);
  const [selected, setSelected] = useState<Deployment | null>(null);
  const [editingId, setEditingId] = useState<string | null>(null);

  // Create / edit draft
  const startType: DeploymentType = initialType ?? "rag";
  const [draft, setDraft] = useState<Omit<Deployment, "id">>({
    name: "",
    description: "",
    agent_type: startType,
    system_prompt: BLUEPRINTS[startType].defaultPrompt,
    provider: "ollama",
    model: "qwen2.5:1.5b",
    temperature: 0.2,
    local_only: true,
    use_rag: BLUEPRINTS[startType].defaults.use_rag ?? true,
    sql_enabled: BLUEPRINTS[startType].defaults.sql_enabled ?? false,
    selected_datasets: [],
    rag_strategy: BLUEPRINTS[startType].defaults.rag_strategy ?? "hybrid",
    embedding_provider: "local_tfidf",
    embedding_model: "tfidf-hash-v1",
    chunking_strategy: "section",
    chunk_size: 1200,
    chunk_overlap: 160,
    delimiter: "\n\n",
    section_pattern: null,
    top_k: 5,
    per_index_k: 30,
    min_confidence: 0.05,
    rrf_k: 60,
    semantic_weight: 0.5,
    lexical_weight: 0.5,
    rerank_enabled: false,
    eval_enabled: true,
    eval_evaluators: ["builtin", "ragas", "deepeval"],
    eval_min_faithfulness: 0.5,
    eval_min_relevance: 0.4,
    eval_min_safety: 0.8,
    eval_min_overall: 0.5,
    allowed_tools: BLUEPRINTS[startType].defaults.allowed_tools ?? ["retrieval_search"],
    status: "deployed",
  });

  // Playground state
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [threadId, setThreadId] = useState<string | null>(null);
  const [prompt, setPrompt] = useState("");
  const [overrideProvider, setOverrideProvider] = useState("ollama");
  const [overrideModel, setOverrideModel] = useState("qwen2.5:1.5b");
  const [verifiedCitation, setVerifiedCitation] = useState<unknown>(null);
  const [indexInfo, setIndexInfo] = useState<IndexStatusPayload | null>(null);
  const [evalHistory, setEvalHistory] = useState<AgentEvalHistory | null>(null);
  const [showEvalDrawer, setShowEvalDrawer] = useState(false);
  const [selectedEvalRun, setSelectedEvalRun] = useState<EvalRunRecord | null>(null);
  const [csvEvalBusy, setCsvEvalBusy] = useState(false);
  const [indexing, setIndexing] = useState(false);

  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");

  async function refresh() {
    const items = await api<Deployment[]>(root, {}, token);
    setDeployments(items);
    if (selected) {
      const updated = items.find((i) => i.id === selected.id);
      if (updated) setSelected(updated);
    }
  }

  useEffect(() => {
    if (!workspaceId) return;
    refresh().catch((e: Error) => setError(e.message));
  }, [workspaceId, token]);

  useEffect(() => {
    if (initialType) {
      applyBlueprint(initialType);
      setView("create");
    }
  }, [initialType]);

  function applyBlueprint(type: DeploymentType) {
    const bp = BLUEPRINTS[type];
    setEditingId(null);
    setDraft({
      name: "",
      description: bp.description,
      agent_type: type,
      system_prompt: bp.defaultPrompt,
      provider: "ollama",
      model: "qwen2.5:1.5b",
      temperature: type === "analytics" ? 0.0 : 0.2,
      local_only: true,
      use_rag: bp.defaults.use_rag ?? false,
      sql_enabled: bp.defaults.sql_enabled ?? false,
      selected_datasets: [],
      rag_strategy: bp.defaults.rag_strategy ?? "hybrid",
      embedding_provider: "local_tfidf",
      embedding_model: "tfidf-hash-v1",
      chunking_strategy: "section",
      chunk_size: 1200,
      chunk_overlap: 160,
      delimiter: "\n\n",
      section_pattern: null,
      top_k: bp.defaults.top_k ?? 5,
      per_index_k: 30,
      min_confidence: bp.defaults.min_confidence ?? 0.05,
      rrf_k: bp.defaults.rrf_k ?? 60,
      semantic_weight: 0.5,
      lexical_weight: 0.5,
      rerank_enabled: false,
      eval_enabled: true,
      eval_evaluators: ["builtin", "ragas", "deepeval"],
      eval_min_faithfulness: 0.5,
      eval_min_relevance: 0.4,
      eval_min_safety: 0.8,
      eval_min_overall: 0.5,
      allowed_tools: bp.defaults.allowed_tools ?? [],
      status: "deployed",
    });
  }

  async function loadIndexStatus(agentId: string) {
    try {
      setIndexInfo(await api<IndexStatusPayload>(`${root}/${agentId}/index-status`, {}, token));
    } catch {
      setIndexInfo(null);
    }
  }

  async function loadEvalHistory(agentId: string) {
    try {
      setEvalHistory(await api<AgentEvalHistory>(`${root}/${agentId}/evaluations`, {}, token));
    } catch {
      setEvalHistory(null);
    }
  }

  async function uploadAssetCsvEval(file: File, agent: Deployment) {
    setCsvEvalBusy(true);
    setError("");
    setStatus("");
    try {
      const form = new FormData();
      form.append("file", file);
      form.append("name", `${agent.name} · CSV Eval`);
      form.append("evaluators", (agent.eval_evaluators ?? ["builtin", "ragas", "deepeval"]).join(","));
      form.append("agent_id", agent.id);
      const created = await api<EvalRunRecord>(
        `/workspaces/${workspaceId}/evaluations/upload-csv`,
        { method: "POST", body: form },
        token,
      );
      await loadEvalHistory(agent.id);
      await refresh();
      setSelectedEvalRun(created);
      setShowEvalDrawer(true);
      setStatus(`CSV evaluation finished for ${agent.name}.`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "CSV evaluation failed");
    } finally {
      setCsvEvalBusy(false);
    }
  }

  async function rebuildIndex(agentId: string) {
    setIndexing(true);
    setError("");
    try {
      await api(`${root}/${agentId}/index`, { method: "POST" }, token);
      await loadIndexStatus(agentId);
      await refresh();
      setStatus("Dedicated vector index rebuilt for this RAG.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Index build failed");
    } finally {
      setIndexing(false);
    }
  }

  function openPlayground(item: Deployment) {
    setSelected(item);
    setOverrideProvider(item.provider);
    setOverrideModel(item.model);
    setTurns([]);
    setThreadId(null);
    setVerifiedCitation(null);
    setError("");
    setIndexInfo(null);
    setEvalHistory(null);
    setShowEvalDrawer(false);
    setSelectedEvalRun(null);
    loadEvalHistory(item.id);
    if (item.use_rag || item.agent_type === "rag" || item.agent_type === "hybrid") {
      loadIndexStatus(item.id);
    }
    setView("playground");
  }

  function openEdit(item: Deployment) {
    setEditingId(item.id);
    setDraft({
      name: item.name,
      description: item.description ?? "",
      agent_type: item.agent_type,
      system_prompt: item.system_prompt,
      provider: item.provider,
      model: item.model,
      temperature: item.temperature,
      local_only: item.local_only,
      use_rag: item.use_rag,
      sql_enabled: item.sql_enabled,
      selected_datasets: item.selected_datasets,
      rag_strategy: item.rag_strategy,
      embedding_provider: item.embedding_provider,
      embedding_model: item.embedding_model,
      chunking_strategy: item.chunking_strategy,
      chunk_size: item.chunk_size,
      chunk_overlap: item.chunk_overlap,
      delimiter: item.delimiter,
      section_pattern: item.section_pattern,
      top_k: item.top_k,
      per_index_k: item.per_index_k,
      min_confidence: item.min_confidence,
      rrf_k: item.rrf_k,
      semantic_weight: item.semantic_weight,
      lexical_weight: item.lexical_weight,
      rerank_enabled: item.rerank_enabled,
      eval_enabled: item.eval_enabled ?? true,
      eval_evaluators: item.eval_evaluators ?? ["builtin", "ragas", "deepeval"],
      eval_min_faithfulness: item.eval_min_faithfulness ?? 0.5,
      eval_min_relevance: item.eval_min_relevance ?? 0.4,
      eval_min_safety: item.eval_min_safety ?? 0.8,
      eval_min_overall: item.eval_min_overall ?? 0.5,
      allowed_tools: item.allowed_tools,
      status: item.status,
    });
    setView("create");
  }

  async function saveDeployment(event: FormEvent) {
    event.preventDefault();
    if (!draft.name.trim()) return;
    setBusy(true);
    setError("");
    setStatus("");
    try {
      const payload = {
        ...draft,
        description: draft.description?.trim() || null,
        local_only: draft.provider === "ollama" ? draft.local_only : false,
      };
      const saved = editingId
        ? await api<Deployment>(`${root}/${editingId}`, { method: "PUT", body: JSON.stringify(payload) }, token)
        : await api<Deployment>(root, { method: "POST", body: JSON.stringify(payload) }, token);
      await refresh();
      setEditingId(null);
      setStatus(`${editingId ? "Updated" : "Deployed"} "${saved.name}".`);
      openPlayground(saved);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Deployment failed");
    } finally {
      setBusy(false);
    }
  }

  async function toggleStatus(item: Deployment) {
    const next = item.status === "deployed" ? "paused" : "deployed";
    try {
      await api(`${root}/${item.id}`, { method: "PUT", body: JSON.stringify({ status: next }) }, token);
      await refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Status update failed");
    }
  }

  async function removeDeployment(item: Deployment) {
    try {
      await api(`${root}/${item.id}`, { method: "DELETE" }, token);
      if (selected?.id === item.id) {
        setSelected(null);
        setView("catalog");
      }
      await refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Delete failed");
    }
  }

  async function sendPlayground(text?: string) {
    const message = (text ?? prompt).trim();
    if (!selected || !message || busy) return;
    setBusy(true);
    setError("");
    setVerifiedCitation(null);
    setTurns((cur) => [...cur, { role: "user", content: message }]);
    setPrompt("");
    try {
      const res = await api<{
        thread_id: string;
        provider: string;
        model: string;
        content: string;
        rag_strategy: string | null;
        citations: CitationItem[];
        sql_result: SqlResult | null;
        tool_context_used: string[];
        deterministic_fallback: boolean;
        evaluation?: EvalSummary | null;
      }>(
        `${root}/${selected.id}/run`,
        {
          method: "POST",
          body: JSON.stringify({
            message,
            thread_id: threadId,
            provider: overrideProvider,
            model: overrideModel,
          }),
        },
        token,
      );
      setThreadId(res.thread_id);
      setTurns((cur) => [
        ...cur,
        {
          role: "assistant",
          content: res.content,
          citations: res.citations,
          sqlResult: res.sql_result,
          evaluation: res.evaluation,
          fallback: res.deterministic_fallback,
          meta: `${res.provider}/${res.model}${res.tool_context_used.length ? ` · ${res.tool_context_used.join(" · ")}` : ""}`,
        },
      ]);
      if (selected.eval_enabled) {
        loadEvalHistory(selected.id);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "Invocation failed");
    } finally {
      setBusy(false);
    }
  }

  async function verifyCitation(citationId: string) {
    try {
      setVerifiedCitation(await api(`/workspaces/${workspaceId}/retrieval/citations/${citationId}`, {}, token));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Citation verification failed");
    }
  }

  const filtered = deployments.filter((item) => filter === "all" || item.agent_type === filter);

  return (
    <div className="stack" style={{ gap: 18 }}>
      <div className="page-header" style={{ marginBottom: 0 }}>
        <div>
          <p className="eyebrow">AI DEPLOYMENTS</p>
          <h1>Deployments Studio</h1>
          <p className="muted">
            Deploy standalone RAG apps, custom agents, SQL/Excel analytics bots, or combined
            multi-tool copilots—each with its own interactive Playground.
          </p>
        </div>
        <div className="row-actions">
          <button
            className={view === "catalog" ? "primary-button" : "secondary-button"}
            onClick={() => setView("catalog")}
          >
            Catalog ({deployments.length})
          </button>
          {allowWrite && (
            <button
              className={view === "create" ? "primary-button" : "secondary-button"}
              onClick={() => {
                applyBlueprint("rag");
                setView("create");
              }}
            >
              + New Deployment
            </button>
          )}
        </div>
      </div>

      {status && <div className="success-banner">{status}</div>}
      {error && <div className="error-banner">{error}</div>}

      {view === "catalog" && (
        <>
          {allowWrite && (
            <div className="blueprint-grid" style={{ marginBottom: 6 }}>
              {(["rag", "agent", "analytics", "hybrid"] as DeploymentType[]).map((type) => {
                const bp = BLUEPRINTS[type];
                return (
                  <button
                    key={type}
                    className="blueprint-card"
                    onClick={() => {
                      applyBlueprint(type);
                      setView("create");
                    }}
                  >
                    <div className="blueprint-icon" style={{ background: bp.bg, color: bp.color }}>
                      {bp.icon}
                    </div>
                    <h3>Deploy {bp.label}</h3>
                    <p>{bp.description}</p>
                    <span className="small" style={{ color: bp.color, fontWeight: 700 }}>
                      Launch wizard →
                    </span>
                  </button>
                );
              })}
            </div>
          )}

          <div className="chip-bar">
            {(["all", "rag", "agent", "analytics", "hybrid"] as const).map((key) => (
              <button
                key={key}
                className={`chip ${filter === key ? "active" : ""}`}
                onClick={() => setFilter(key)}
              >
                {key === "all"
                  ? `All (${deployments.length})`
                  : `${BLUEPRINTS[key].short} (${deployments.filter((d) => d.agent_type === key).length})`}
              </button>
            ))}
          </div>

          {filtered.length ? (
            <div className="card-grid-2">
              {filtered.map((item) => {
                const bp = BLUEPRINTS[item.agent_type] ?? BLUEPRINTS.agent;
                return (
                  <div className="deploy-card" key={item.id}>
                    <div className="panel-heading" style={{ marginBottom: 0 }}>
                      <div className="row-actions">
                        <span className={`type-pill ${item.agent_type}`}>{bp.short}</span>
                        <span className={`status ${item.status}`}>{item.status}</span>
                      </div>
                      <span className="xs muted">{item.provider}/{item.model}</span>
                    </div>
                    <h3>{item.name}</h3>
                    <p className="small muted">{item.description || item.system_prompt.slice(0, 120)}</p>
                    <div className="deploy-card-meta">
                      {item.use_rag && (() => {
                        const badge = EMBED_BADGE_MAP[item.index_status ?? "not_embedded"] ?? EMBED_BADGE_MAP.not_embedded;
                        return (
                          <>
                            <span className={`status ${badge.cls}`}>
                              {badge.label}{item.indexed_chunk_count ? ` · ${item.indexed_chunk_count} chunks` : ""}
                            </span>
                            <span className="badge">{item.embedding_provider}/{item.embedding_model}</span>
                            <span className="badge">{item.chunking_strategy} · {item.rag_strategy}</span>
                          </>
                        );
                      })()}
                      {item.sql_enabled && <span className="badge">SQL + DuckDB Parity</span>}
                      {item.eval_enabled && (
                        <span className={`status ${item.eval_pass_rate !== null && item.eval_pass_rate !== undefined && item.eval_pass_rate < 0.8 ? "draft" : ""}`}>
                          Eval {item.eval_run_count ? `${Math.round((item.eval_pass_rate ?? 0) * 100)}% pass (${item.eval_run_count})` : `min ${Math.round(item.eval_min_overall * 100)}%`}
                        </span>
                      )}
                      {item.selected_datasets.length > 0 && (
                        <span className="badge">{item.selected_datasets.length} scoped source(s)</span>
                      )}
                    </div>
                    <div className="row-actions" style={{ marginTop: "auto", paddingTop: 6 }}>
                      <button className="primary-button btn-sm" onClick={() => openPlayground(item)}>
                        Open Playground →
                      </button>
                      {allowWrite && (
                        <>
                          <button className="secondary-button btn-sm" onClick={() => openEdit(item)}>
                            Configure
                          </button>
                          <button className="secondary-button btn-sm" onClick={() => toggleStatus(item)}>
                            {item.status === "deployed" ? "Pause" : "Deploy"}
                          </button>
                          <button className="danger-button btn-sm" onClick={() => removeDeployment(item)}>
                            Delete
                          </button>
                        </>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          ) : (
            <div className="panel empty-state">
              <p>No deployments match this filter yet.</p>
              <p className="small">
                Pick a blueprint above or click <b>Create synthetic demo</b> in Data Sources to seed
                one of every deployment type automatically.
              </p>
            </div>
          )}
        </>
      )}

      {view === "create" && (
        <form className="panel stack" onSubmit={saveDeployment}>
          <div className="panel-heading" style={{ marginBottom: 4 }}>
            <div>
              <h2>{editingId ? "Edit Deployment" : "Create Deployment"}</h2>
              <p className="small muted">Choose a blueprint, attach data sources, select a model, and deploy.</p>
            </div>
            <button type="button" className="secondary-button btn-sm" onClick={() => setView("catalog")}>
              ← Back to catalog
            </button>
          </div>

          <div className="chip-bar">
            {(["rag", "agent", "analytics", "hybrid"] as DeploymentType[]).map((type) => (
              <button
                type="button"
                key={type}
                className={`chip ${draft.agent_type === type ? "active" : ""}`}
                onClick={() => {
                  const bp = BLUEPRINTS[type];
                  setDraft((cur) => ({
                    ...cur,
                    agent_type: type,
                    system_prompt: editingId ? cur.system_prompt : bp.defaultPrompt,
                    use_rag: bp.defaults.use_rag ?? cur.use_rag,
                    sql_enabled: bp.defaults.sql_enabled ?? cur.sql_enabled,
                    rag_strategy: bp.defaults.rag_strategy ?? cur.rag_strategy,
                    allowed_tools: bp.defaults.allowed_tools ?? cur.allowed_tools,
                  }));
                }}
              >
                {BLUEPRINTS[type].icon} {BLUEPRINTS[type].label}
              </button>
            ))}
          </div>

          <div className="card-grid-2">
            <label>
              Deployment name
              <input
                required
                placeholder={`e.g. ${BLUEPRINTS[draft.agent_type].label} — Production`}
                value={draft.name}
                onChange={(e) => setDraft({ ...draft, name: e.target.value })}
              />
            </label>
            <label>
              Description
              <input
                placeholder="Purpose and audience"
                value={draft.description ?? ""}
                onChange={(e) => setDraft({ ...draft, description: e.target.value })}
              />
            </label>
          </div>

          <div>
            <span className="small muted" style={{ display: "block", marginBottom: 6 }}>
              Model &amp; Provider
            </span>
            <ModelPicker
              token={token}
              workspaceId={workspaceId}
              provider={draft.provider}
              model={draft.model}
              onChange={(nextProvider, nextModel) =>
                setDraft((cur) => ({
                  ...cur,
                  provider: nextProvider,
                  model: nextModel,
                  local_only: nextProvider === "ollama" ? cur.local_only : false,
                }))
              }
            />
          </div>

          <label>
            System prompt
            <textarea
              required
              rows={4}
              value={draft.system_prompt}
              onChange={(e) => setDraft({ ...draft, system_prompt: e.target.value })}
            />
          </label>

          <div className="card-grid-3">
            <label>
              Temperature ({draft.temperature.toFixed(1)})
              <input
                type="range"
                min={0}
                max={1.5}
                step={0.1}
                value={draft.temperature}
                onChange={(e) => setDraft({ ...draft, temperature: Number(e.target.value) })}
              />
            </label>
            <label>
              Deployment status
              <select
                value={draft.status}
                onChange={(e) => setDraft({ ...draft, status: e.target.value as Deployment["status"] })}
              >
                <option value="deployed">Deployed (Live)</option>
                <option value="draft">Draft</option>
                <option value="paused">Paused</option>
              </select>
            </label>
            <div style={{ display: "flex", gap: 14, alignItems: "center", paddingTop: 18, flexWrap: "wrap" }}>
              <label className="inline-check">
                <input
                  type="checkbox"
                  checked={draft.local_only}
                  onChange={(e) => setDraft({ ...draft, local_only: e.target.checked })}
                />
                Local-only
              </label>
              <label className="inline-check">
                <input
                  type="checkbox"
                  checked={draft.use_rag}
                  onChange={(e) => setDraft({ ...draft, use_rag: e.target.checked })}
                />
                Enable RAG
              </label>
              <label className="inline-check">
                <input
                  type="checkbox"
                  checked={draft.sql_enabled}
                  onChange={(e) => setDraft({ ...draft, sql_enabled: e.target.checked })}
                />
                Enable SQL/Excel
              </label>
            </div>
          </div>

          {draft.use_rag && (
            <div className="panel panel-tight stack" style={{ background: "var(--surface-alt)", gap: 12 }}>
              <b className="small">Per-RAG Embedding, Chunking &amp; Hybrid RRF Strategy</b>
              <div className="card-grid-3">
                <label>
                  Embedding provider
                  <select
                    value={draft.embedding_provider}
                    onChange={(e) => {
                      const prov = e.target.value;
                      const defaults: Record<string, string> = {
                        local_tfidf: "tfidf-hash-v1",
                        ollama: "nomic-embed-text",
                        google: "gemini-embedding-001",
                        huggingface: "BAAI/bge-small-en-v1.5",
                        openai_compatible: "text-embedding-3-small",
                      };
                      setDraft({
                        ...draft,
                        embedding_provider: prov,
                        embedding_model: defaults[prov] ?? draft.embedding_model,
                      });
                    }}
                  >
                    <option value="local_tfidf">local_tfidf (offline 384-dim)</option>
                    <option value="ollama">ollama (local neural)</option>
                    <option value="google">google (Gemini API)</option>
                    <option value="huggingface">huggingface</option>
                    <option value="openai_compatible">openai_compatible</option>
                  </select>
                </label>
                <label>
                  Embedding model
                  <select
                    value={draft.embedding_model}
                    onChange={(e) => setDraft({ ...draft, embedding_model: e.target.value })}
                  >
                    {Array.from(
                      new Set([
                        draft.embedding_model,
                        ...({
                          local_tfidf: ["tfidf-hash-v1"],
                          ollama: [
                            "nomic-embed-text",
                            "mxbai-embed-large",
                            "bge-m3",
                            "all-minilm",
                            "snowflake-arctic-embed",
                            "bge-large",
                            "qwen3-embedding",
                          ],
                          google: ["gemini-embedding-001", "text-embedding-004"],
                          huggingface: [
                            "BAAI/bge-small-en-v1.5",
                            "BAAI/bge-base-en-v1.5",
                            "BAAI/bge-large-en-v1.5",
                            "BAAI/bge-m3",
                            "sentence-transformers/all-MiniLM-L6-v2",
                            "sentence-transformers/all-mpnet-base-v2",
                            "intfloat/multilingual-e5-large",
                          ],
                          openai_compatible: [
                            "text-embedding-3-small",
                            "text-embedding-3-large",
                            "text-embedding-ada-002",
                          ],
                        }[draft.embedding_provider] ?? []),
                      ]),
                    ).map((m) => (
                      <option key={m} value={m}>
                        {m}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  Chunking strategy
                  <select
                    value={draft.chunking_strategy}
                    onChange={(e) =>
                      setDraft({
                        ...draft,
                        chunking_strategy: e.target.value as Deployment["chunking_strategy"],
                      })
                    }
                  >
                    <option value="section">Section (headings)</option>
                    <option value="page">Page (full page/row)</option>
                    <option value="delimiter">Delimiter</option>
                    <option value="fixed">Fixed window</option>
                  </select>
                </label>
              </div>
              <div className="card-grid-3">
                <label>
                  Chunk size (chars)
                  <input
                    type="number"
                    min={64}
                    max={8192}
                    value={draft.chunk_size}
                    onChange={(e) => setDraft({ ...draft, chunk_size: Number(e.target.value) })}
                  />
                </label>
                <label>
                  Overlap (chars)
                  <input
                    type="number"
                    min={0}
                    max={2048}
                    value={draft.chunk_overlap}
                    onChange={(e) => setDraft({ ...draft, chunk_overlap: Number(e.target.value) })}
                  />
                </label>
                {draft.chunking_strategy === "delimiter" ? (
                  <label>
                    Delimiter
                    <input
                      value={draft.delimiter}
                      onChange={(e) => setDraft({ ...draft, delimiter: e.target.value })}
                    />
                  </label>
                ) : (
                  <label>
                    Section regex (optional)
                    <input
                      placeholder="^#{1,3}\\s+"
                      value={draft.section_pattern ?? ""}
                      onChange={(e) => setDraft({ ...draft, section_pattern: e.target.value || null })}
                    />
                  </label>
                )}
              </div>
              <div className="card-grid-3">
                <label>
                  RAG mode
                  <select
                    value={draft.rag_strategy}
                    onChange={(e) => setDraft({ ...draft, rag_strategy: e.target.value })}
                  >
                    <option value="hybrid">Hybrid (BM25 + Semantic + RRF)</option>
                    <option value="semantic">Semantic (Dense Vector)</option>
                    <option value="bm25">Lexical (BM25)</option>
                    <option value="tfidf">TF-IDF N-gram</option>
                    <option value="exact_field">Exact Field / Code</option>
                    <option value="rerank">Hybrid RRF + Rerank</option>
                    <option value="auto">Auto (Advisor)</option>
                  </select>
                </label>
                <label>
                  Top K ({draft.top_k})
                  <input
                    type="number"
                    min={1}
                    max={20}
                    value={draft.top_k}
                    onChange={(e) => setDraft({ ...draft, top_k: Number(e.target.value) })}
                  />
                </label>
                <label>
                  Min confidence ({draft.min_confidence.toFixed(2)})
                  <input
                    type="number"
                    min={0}
                    max={1}
                    step={0.05}
                    value={draft.min_confidence}
                    onChange={(e) => setDraft({ ...draft, min_confidence: Number(e.target.value) })}
                  />
                </label>
              </div>
              <div className="card-grid-3">
                <label>
                  RRF k ({draft.rrf_k})
                  <input
                    type="number"
                    min={1}
                    max={500}
                    value={draft.rrf_k}
                    onChange={(e) => setDraft({ ...draft, rrf_k: Number(e.target.value) })}
                  />
                </label>
                <label>
                  Semantic / Lexical weight
                  <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 6 }}>
                    <input
                      type="number"
                      min={0}
                      max={5}
                      step={0.1}
                      value={draft.semantic_weight}
                      onChange={(e) => setDraft({ ...draft, semantic_weight: Number(e.target.value) })}
                    />
                    <input
                      type="number"
                      min={0}
                      max={5}
                      step={0.1}
                      value={draft.lexical_weight}
                      onChange={(e) => setDraft({ ...draft, lexical_weight: Number(e.target.value) })}
                    />
                  </div>
                </label>
                <label className="inline-check" style={{ paddingTop: 18 }}>
                  <input
                    type="checkbox"
                    checked={draft.rerank_enabled}
                    onChange={(e) => setDraft({ ...draft, rerank_enabled: e.target.checked })}
                  />
                  Enable exact/coverage rerank
                </label>
              </div>
            </div>
          )}

          {datasets.length > 0 && (
            <div>
              <span className="small muted" style={{ display: "block", marginBottom: 6 }}>
                Scope to specific data sources (leave unchecked to allow all workspace sources)
              </span>
              <div className="row-actions">
                {datasets.map((ds) => {
                  const checked = draft.selected_datasets.includes(ds.name);
                  return (
                    <label className="inline-check" key={ds.id} style={{ padding: "5px 10px", background: "var(--surface)", border: "1px solid var(--border)", borderRadius: 8 }}>
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={(e) =>
                          setDraft({
                            ...draft,
                            selected_datasets: e.target.checked
                              ? [...draft.selected_datasets, ds.name]
                              : draft.selected_datasets.filter((n) => n !== ds.name),
                          })
                        }
                      />
                      {ds.name}
                    </label>
                  );
                })}
              </div>
            </div>
          )}

          <div>
            <span className="small muted" style={{ display: "block", marginBottom: 6 }}>
              Allowed Tools
            </span>
            <div className="row-actions">
              {ALL_TOOLS.map((tool) => (
                <label className="inline-check" key={tool}>
                  <input
                    type="checkbox"
                    checked={draft.allowed_tools.includes(tool)}
                    onChange={(e) =>
                      setDraft({
                        ...draft,
                        allowed_tools: e.target.checked
                          ? [...draft.allowed_tools, tool]
                          : draft.allowed_tools.filter((t) => t !== tool),
                      })
                    }
                  />
                  {tool}
                </label>
              ))}
            </div>
          </div>

          <div className="panel panel-tight stack" style={{ background: "var(--surface-alt)", gap: 10 }}>
            <div className="panel-heading" style={{ marginBottom: 0 }}>
              <b className="small">Per-Asset Evaluation &amp; Quality Gate Thresholds</b>
              <label className="inline-check">
                <input
                  type="checkbox"
                  checked={draft.eval_enabled}
                  onChange={(e) => setDraft({ ...draft, eval_enabled: e.target.checked })}
                />
                Enable live eval
              </label>
            </div>
            {draft.eval_enabled && (
              <>
                <div className="row-actions">
                  {[
                    ["builtin", "Built-in"],
                    ["ragas", "RAGAS (local)"],
                    ["deepeval", "DeepEval Safety"],
                    ["bleu", "BLEU"],
                    ["rouge", "ROUGE"],
                  ].map(([id, label]) => (
                    <label className="inline-check" key={id}>
                      <input
                        type="checkbox"
                        checked={draft.eval_evaluators.includes(id)}
                        onChange={(e) =>
                          setDraft({
                            ...draft,
                            eval_evaluators: e.target.checked
                              ? [...draft.eval_evaluators, id]
                              : draft.eval_evaluators.filter((x) => x !== id),
                          })
                        }
                      />
                      {label}
                    </label>
                  ))}
                </div>
                <div className="card-grid-2">
                  <label>
                    Min faithfulness ({Math.round(draft.eval_min_faithfulness * 100)}%)
                    <input
                      type="range"
                      min={0}
                      max={1}
                      step={0.05}
                      value={draft.eval_min_faithfulness}
                      onChange={(e) => setDraft({ ...draft, eval_min_faithfulness: Number(e.target.value) })}
                    />
                  </label>
                  <label>
                    Min relevance ({Math.round(draft.eval_min_relevance * 100)}%)
                    <input
                      type="range"
                      min={0}
                      max={1}
                      step={0.05}
                      value={draft.eval_min_relevance}
                      onChange={(e) => setDraft({ ...draft, eval_min_relevance: Number(e.target.value) })}
                    />
                  </label>
                  <label>
                    Min safety ({Math.round(draft.eval_min_safety * 100)}%)
                    <input
                      type="range"
                      min={0}
                      max={1}
                      step={0.05}
                      value={draft.eval_min_safety}
                      onChange={(e) => setDraft({ ...draft, eval_min_safety: Number(e.target.value) })}
                    />
                  </label>
                  <label>
                    Min overall ({Math.round(draft.eval_min_overall * 100)}%)
                    <input
                      type="range"
                      min={0}
                      max={1}
                      step={0.05}
                      value={draft.eval_min_overall}
                      onChange={(e) => setDraft({ ...draft, eval_min_overall: Number(e.target.value) })}
                    />
                  </label>
                </div>
              </>
            )}
          </div>

          <div className="row-actions" style={{ justifyContent: "flex-end" }}>
            <button type="button" className="secondary-button" onClick={() => setView("catalog")}>
              Cancel
            </button>
            <button className="primary-button" type="submit" disabled={busy}>
              {editingId ? "Save & Open Playground" : "Deploy & Open Playground →"}
            </button>
          </div>
        </form>
      )}

      {view === "playground" && selected && (
        <div className="split-studio">
          <aside className="panel stack" style={{ gap: 14 }}>
            <div className="panel-heading" style={{ marginBottom: 0 }}>
              <div className="row-actions">
                <span className={`type-pill ${selected.agent_type}`}>
                  {BLUEPRINTS[selected.agent_type]?.short ?? selected.agent_type}
                </span>
                <span className={`status ${selected.status}`}>{selected.status}</span>
              </div>
              {allowWrite && (
                <button className="secondary-button btn-sm" onClick={() => openEdit(selected)}>
                  Edit config
                </button>
              )}
            </div>
            <div>
              <h2>{selected.name}</h2>
              <p className="small muted">{selected.description}</p>
            </div>

            <div className="stack" style={{ gap: 8 }}>
              <span className="xs muted" style={{ fontWeight: 700, textTransform: "uppercase" }}>
                Switch deployment
              </span>
              <select
                value={selected.id}
                onChange={(e) => {
                  const found = deployments.find((d) => d.id === e.target.value);
                  if (found) openPlayground(found);
                }}
              >
                {deployments.map((d) => (
                  <option key={d.id} value={d.id}>
                    [{BLUEPRINTS[d.agent_type]?.short}] {d.name}
                  </option>
                ))}
              </select>
            </div>

            <div className="stack" style={{ gap: 6 }}>
              <span className="xs muted" style={{ fontWeight: 700, textTransform: "uppercase" }}>
                Override model for this session
              </span>
              <ModelPicker
                compact
                token={token}
                workspaceId={workspaceId}
                provider={overrideProvider}
                model={overrideModel}
                onChange={(p, m) => {
                  setOverrideProvider(p);
                  setOverrideModel(m);
                }}
              />
            </div>

            <div className="panel panel-tight" style={{ background: "var(--surface-alt)" }}>
              <span className="xs muted" style={{ fontWeight: 700, textTransform: "uppercase" }}>
                Active system prompt
              </span>
              <p className="small" style={{ marginTop: 6 }}>{selected.system_prompt}</p>
            </div>

            <div className="deploy-card-meta">
              {selected.use_rag && (
                <span className="badge">
                  {selected.embedding_provider}/{selected.embedding_model} · {selected.chunking_strategy} · {selected.rag_strategy} · K={selected.top_k}
                </span>
              )}
              {selected.sql_enabled && <span className="badge">DuckDB SQL + Pandas Parity</span>}
            </div>

            {(selected.use_rag || selected.agent_type === "rag" || selected.agent_type === "hybrid") && (
              <div className="panel panel-tight stack" style={{ background: "var(--surface-alt)", gap: 8 }}>
                <div className="panel-heading" style={{ marginBottom: 0 }}>
                  <span className="xs muted" style={{ fontWeight: 700, textTransform: "uppercase" }}>
                    Dedicated Index Status
                  </span>
                  {(() => {
                    const st = indexInfo?.overall_status ?? selected.index_status ?? "not_embedded";
                    const b = EMBED_BADGE_MAP[st] ?? EMBED_BADGE_MAP.not_embedded;
                    return <span className={`status ${b.cls}`}>{indexing ? "IN PROGRESS…" : b.label}</span>;
                  })()}
                </div>
                {indexInfo?.latest_index && (
                  <p className="xs muted">
                    {indexInfo.latest_index.chunk_count} chunks · {indexInfo.latest_index.embedding_dim}-dim · {indexInfo.latest_index.duration_ms} ms
                  </p>
                )}
                {indexInfo && indexInfo.documents.length > 0 && (
                  <div className="stack" style={{ gap: 4 }}>
                    {indexInfo.documents.map((doc) => {
                      const b = EMBED_BADGE_MAP[doc.status] ?? EMBED_BADGE_MAP.not_embedded;
                      return (
                        <div key={doc.dataset_id} style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 6, fontSize: 11.5, minWidth: 0 }}>
                          <span style={{ minWidth: 0, flex: 1, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                            {doc.dataset_name} <span className="muted">v{doc.current_version}</span>
                          </span>
                          <span className={`status ${b.cls}`} style={{ fontSize: 10, padding: "2px 6px" }}>
                            {b.label}{doc.chunk_count ? ` (${doc.chunk_count})` : ""}
                          </span>
                        </div>
                      );
                    })}
                  </div>
                )}
                {allowWrite && (
                  <button
                    type="button"
                    className="secondary-button btn-sm"
                    disabled={indexing}
                    onClick={() => rebuildIndex(selected.id)}
                  >
                    {indexing ? "Embedding chunks…" : indexInfo?.latest_index ? "↻ Rebuild Index" : "Build Index Now"}
                  </button>
                )}
              </div>
            )}

            <div className="panel panel-tight stack" style={{ background: "var(--surface-alt)", gap: 6 }}>
              <div className="panel-heading" style={{ marginBottom: 0 }}>
                <span className="xs muted" style={{ fontWeight: 700, textTransform: "uppercase" }}>
                  Live Evaluation Gate
                </span>
                {selected.eval_enabled ? (
                  <span
                    className={`status ${
                      evalHistory?.pass_rate !== null &&
                      evalHistory?.pass_rate !== undefined &&
                      evalHistory.pass_rate < 0.8
                        ? "failed"
                        : ""
                    }`}
                  >
                    {evalHistory && evalHistory.total_runs > 0
                      ? `${Math.round((evalHistory.pass_rate ?? 0) * 100)}% PASS (${evalHistory.total_runs})`
                      : "ENABLED"}
                  </span>
                ) : (
                  <span className="status not-configured">OFF</span>
                )}
              </div>
              {selected.eval_enabled && (
                <>
                  <p className="xs muted">
                    {(selected.eval_evaluators ?? ["builtin"]).join(" · ")}
                  </p>
                  <p className="xs muted">
                    Min: F {Math.round(selected.eval_min_faithfulness * 100)}% · R{" "}
                    {Math.round(selected.eval_min_relevance * 100)}% · S{" "}
                    {Math.round(selected.eval_min_safety * 100)}% · Overall{" "}
                    {Math.round(selected.eval_min_overall * 100)}%
                  </p>
                </>
              )}
              <div className="row-actions" style={{ marginTop: 2 }}>
                <button
                  type="button"
                  className="secondary-button btn-sm"
                  onClick={() => setShowEvalDrawer((cur) => !cur)}
                >
                  {showEvalDrawer ? "Hide eval metrics" : `Inspect runs (${evalHistory?.total_runs ?? 0})`}
                </button>
                {allowWrite && (
                  <label
                    className="secondary-button btn-sm"
                    style={{ display: "inline-flex", cursor: csvEvalBusy ? "wait" : "pointer", fontWeight: 600 }}
                  >
                    {csvEvalBusy ? "Running CSV…" : "Upload CSV Eval"}
                    <input
                      type="file"
                      accept=".csv,text/csv"
                      disabled={csvEvalBusy}
                      style={{ display: "none" }}
                      onChange={(e) => {
                        const f = e.target.files?.[0];
                        e.target.value = "";
                        if (f) uploadAssetCsvEval(f, selected);
                      }}
                    />
                  </label>
                )}
              </div>
            </div>

            <div className="stack" style={{ gap: 6 }}>
              <span className="xs muted" style={{ fontWeight: 700, textTransform: "uppercase" }}>
                Try a prompt
              </span>
              {(BLUEPRINTS[selected.agent_type]?.sampleQueries ?? []).map((q) => (
                <button
                  key={q}
                  type="button"
                  className="secondary-button btn-sm"
                  style={{ justifyContent: "flex-start", textAlign: "left", whiteSpace: "normal" }}
                  onClick={() => sendPlayground(q)}
                >
                  ↗ {q}
                </button>
              ))}
            </div>
          </aside>

          <section className="stack" style={{ gap: 12 }}>
            <div className="chat-window" style={{ minHeight: 460, maxHeight: "64vh" }}>
              {turns.length === 0 ? (
                <div className="empty-state">
                  <div className="blueprint-icon" style={{ background: BLUEPRINTS[selected.agent_type]?.bg, color: BLUEPRINTS[selected.agent_type]?.color }}>
                    {BLUEPRINTS[selected.agent_type]?.icon}
                  </div>
                  <h3>{selected.name} is live</h3>
                  <p className="small">Ask a question or click any sample prompt on the left.</p>
                </div>
              ) : (
                turns.map((turn, idx) => (
                  <div className={`msg ${turn.role}`} key={idx}>
                    <div className="msg-avatar">{turn.role === "user" ? "U" : "MW"}</div>
                    <div style={{ minWidth: 0, flex: 1 }}>
                      <div className="msg-bubble" style={{ whiteSpace: "pre-wrap" }}>
                        {turn.content}
                      </div>
                      {turn.meta && (
                        <div className="xs muted" style={{ marginTop: 4, display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
                          <span>
                            {turn.meta}
                            {turn.fallback ? " · grounded deterministic mode" : ""}
                          </span>
                          {turn.evaluation && (
                            <span className={`status ${turn.evaluation.passed ? "" : "failed"}`} style={{ fontSize: 10, padding: "2px 6px" }}>
                              {turn.evaluation.passed ? "EVAL PASS" : "EVAL FAIL"} · {Math.round(turn.evaluation.overall_score * 100)}%
                            </span>
                          )}
                        </div>
                      )}
                      {turn.evaluation?.threshold_failures && turn.evaluation.threshold_failures.length > 0 && (
                        <div className="warn-banner" style={{ marginTop: 4 }}>
                          Threshold breach: {turn.evaluation.threshold_failures.join(" · ")}
                        </div>
                      )}

                      {turn.sqlResult && (
                        <div className="panel panel-tight stack" style={{ marginTop: 10, gap: 10 }}>
                          <div className="panel-heading" style={{ marginBottom: 0 }}>
                            <b className="small">
                              SQL Result · {turn.sqlResult.dataset}.{turn.sqlResult.source} ({turn.sqlResult.row_count} rows)
                            </b>
                            <span className="status">
                              {turn.sqlResult.parity_matches ? "Pandas = SQL Parity ✓" : "SQL"}
                            </span>
                          </div>
                          <pre className="sql-box">{turn.sqlResult.sql}</pre>
                          <div className="table-wrap">
                            <table className="studio-table">
                              <thead>
                                <tr>
                                  {turn.sqlResult.columns.map((col) => (
                                    <th key={col}>{col}</th>
                                  ))}
                                </tr>
                              </thead>
                              <tbody>
                                {turn.sqlResult.rows.slice(0, 10).map((row, ri) => (
                                  <tr key={ri}>
                                    {turn.sqlResult!.columns.map((col) => (
                                      <td key={col}>{String(row[col] ?? "")}</td>
                                    ))}
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          </div>
                        </div>
                      )}

                      {turn.citations && turn.citations.length > 0 && (
                        <div style={{ marginTop: 8 }}>
                          {turn.citations.map((c, ci) => (
                            <div className="citation-card" key={c.citation_id}>
                              <div className="panel-heading" style={{ marginBottom: 4 }}>
                                <b className="small">
                                  [{ci + 1}] {c.dataset_name}/{c.table_name}
                                  {c.heading ? ` · ${c.heading}` : ""}
                                </b>
                                <div className="row-actions">
                                  <span className="conf-meter">
                                    <span className="conf-track">
                                      <span
                                        className="conf-fill"
                                        style={{ width: `${Math.round(c.confidence * 100)}%` }}
                                      />
                                    </span>
                                    {(c.confidence * 100).toFixed(0)}%
                                  </span>
                                  <button
                                    type="button"
                                    className="secondary-button btn-sm"
                                    style={{ padding: "2px 8px", fontSize: 11 }}
                                    onClick={() => verifyCitation(c.citation_id)}
                                  >
                                    Verify
                                  </button>
                                </div>
                              </div>
                              <p className="small muted">{c.excerpt}</p>
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  </div>
                ))
              )}
              {busy && <p className="small muted">Running deployment…</p>}
            </div>

            {showEvalDrawer && (
              <div className="panel panel-tight stack" style={{ gap: 10 }}>
                <div className="panel-heading" style={{ marginBottom: 0 }}>
                  <b className="small">{selected.name} · Evaluation History &amp; Finer Metrics</b>
                  <button
                    type="button"
                    className="ghost-button btn-sm"
                    onClick={() => setShowEvalDrawer(false)}
                  >
                    Close
                  </button>
                </div>
                {evalHistory && evalHistory.runs.length > 0 ? (
                  <div className="table-wrap">
                    <table className="studio-table">
                      <thead>
                        <tr>
                          <th>Run</th>
                          <th>Status</th>
                          <th>Overall</th>
                          <th>Time</th>
                          <th>Details</th>
                        </tr>
                      </thead>
                      <tbody>
                        {evalHistory.runs.map((r) => (
                          <tr
                            key={r.id}
                            style={{
                              cursor: "pointer",
                              background:
                                selectedEvalRun?.id === r.id ? "var(--primary-soft)" : undefined,
                            }}
                            onClick={() =>
                              setSelectedEvalRun(selectedEvalRun?.id === r.id ? null : r)
                            }
                          >
                            <td><b>{r.name}</b></td>
                            <td>
                              <span className={`status ${r.passed === false ? "failed" : ""}`}>
                                {r.passed === false ? "FAIL" : "PASS"}
                              </span>
                            </td>
                            <td>
                              {typeof r.results?.summary?.overall_score === "number"
                                ? `${(r.results.summary.overall_score * 100).toFixed(0)}%`
                                : "—"}
                            </td>
                            <td>{new Date(r.created_at).toLocaleString()}</td>
                            <td>
                              <button
                                type="button"
                                className="secondary-button btn-sm"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  setSelectedEvalRun(selectedEvalRun?.id === r.id ? null : r);
                                }}
                              >
                                {selectedEvalRun?.id === r.id ? "Hide" : "Inspect"}
                              </button>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ) : (
                  <p className="xs muted">
                    No evaluation runs yet. Send a message or upload a <code>question,expected</code> CSV.
                  </p>
                )}
                {selectedEvalRun && (
                  <EvalRunDetails
                    run={selectedEvalRun}
                    onClose={() => setSelectedEvalRun(null)}
                  />
                )}
              </div>
            )}

            {!!verifiedCitation && (
              <div className="panel panel-tight" style={{ background: "var(--teal-soft)", borderColor: "#99f6e4" }}>
                <div className="panel-heading" style={{ marginBottom: 6 }}>
                  <b className="small">Verified citation audit</b>
                  <button className="ghost-button btn-sm" onClick={() => setVerifiedCitation(null)}>Close</button>
                </div>
                <pre className="sql-box" style={{ maxHeight: 200 }}>
                  {JSON.stringify(verifiedCitation, null, 2)}
                </pre>
              </div>
            )}

            <form
              className="chat-composer"
              onSubmit={(e) => {
                e.preventDefault();
                sendPlayground();
              }}
            >
              <textarea
                rows={2}
                placeholder={`Message ${selected.name}…`}
                value={prompt}
                onChange={(e) => setPrompt(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !e.shiftKey) {
                    e.preventDefault();
                    sendPlayground();
                  }
                }}
              />
              <div className="row-actions" style={{ justifyContent: "space-between" }}>
                <button
                  type="button"
                  className="ghost-button btn-sm"
                  onClick={() => {
                    setTurns([]);
                    setThreadId(null);
                  }}
                >
                  New session
                </button>
                <button className="primary-button" type="submit" disabled={busy || !prompt.trim()}>
                  {busy ? "Running…" : "Send ↑"}
                </button>
              </div>
            </form>
          </section>
        </div>
      )}
    </div>
  );
}
