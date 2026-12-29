"use client";

import { useEffect, useState } from "react";
import { api, Dataset } from "../lib/api";
import { downloadCsv, downloadJson } from "../lib/export";
import {
  canDeleteWorkspace,
  canManageMembers,
  canModifyMember,
  canReview,
  canWrite,
  normalizeRole,
  ROLE_SUMMARY,
} from "../lib/rbac";

export function KnowledgePanel({
  datasets,
  token,
  workspaceId,
}: {
  datasets: Dataset[];
  token: string;
  workspaceId: string;
}) {
  const root = `/workspaces/${workspaceId}/retrieval`;
  const [query, setQuery] = useState("");
  const [strategy, setStrategy] = useState("hybrid");
  const [topK, setTopK] = useState(5);
  const [minConf, setMinConf] = useState(0);
  const [datasetFilter, setDatasetFilter] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [results, setResults] = useState<{
    strategy: string;
    used_vector_index: boolean;
    total_chunks: number;
    filtered_out_count: number;
    duration_ms: number;
    citations: {
      citation_id: string;
      rank: number;
      confidence: number;
      score: number;
      lexical_rank: number | null;
      lexical_score: number | null;
      semantic_rank: number | null;
      semantic_score: number | null;
      dataset_name: string;
      table_name: string;
      heading: string | null;
      locator: Record<string, string | number>;
      excerpt: string;
    }[];
  } | null>(null);
  const [verifiedCitation, setVerifiedCitation] = useState<unknown>(null);
  const [docStatuses, setDocStatuses] = useState<
    {
      dataset_id: string;
      dataset_name: string;
      current_version: number;
      indexed_version: number | null;
      status: string;
      chunk_count: number;
      embedding_provider: string | null;
      embedding_model: string | null;
      chunking_strategy: string | null;
      rag_names: string[];
    }[]
  >([]);

  useEffect(() => {
    api<typeof docStatuses>(`${root}/document-status`, {}, token)
      .then(setDocStatuses)
      .catch(() => setDocStatuses([]));
  }, [root, token, datasets.length]);

  async function runSearch() {
    if (!query.trim()) return;
    setBusy(true);
    setError("");
    setVerifiedCitation(null);
    try {
      setResults(
        await api(
          `${root}/search`,
          {
            method: "POST",
            body: JSON.stringify({
              query: query.trim(),
              strategy,
              top_k: topK,
              min_confidence: minConf,
              dataset: datasetFilter || null,
            }),
          },
          token,
        ),
      );
    } catch (e) {
      setError(e instanceof Error ? e.message : "Search failed");
    } finally {
      setBusy(false);
    }
  }

  async function verify(citationId: string) {
    setError("");
    try {
      setVerifiedCitation(await api(`${root}/citations/${citationId}`, {}, token));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Citation verification failed");
    }
  }

  return (
    <div className="stack" style={{ gap: 18 }}>
      <div className="page-header" style={{ marginBottom: 4 }}>
        <div>
          <p className="eyebrow">RAG SEARCH</p>
          <h1>Knowledge</h1>
          <p className="muted">
            Search across Word docs, PDFs, Markdown runbooks, SQL DB notes, and CSVs with
            lexical, semantic, and hybrid RRF retrieval.
          </p>
        </div>
      </div>

      {error && <p className="error">{error}</p>}

      <section className="panel stack" style={{ gap: 12 }}>
        <div className="card-grid-3" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(160px, 1fr))" }}>
          <label>
            Query
            <input
              placeholder="e.g. Error E402, refund SLA, Redwood Consulting…"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
          </label>
          <label>
            RAG mode
            <select value={strategy} onChange={(e) => setStrategy(e.target.value)}>
              <option value="hybrid">Hybrid (RRF)</option>
              <option value="semantic">Semantic (vector)</option>
              <option value="bm25">Lexical (BM25)</option>
              <option value="tfidf">TF-IDF char n-gram</option>
              <option value="exact_field">Exact code</option>
              <option value="rerank">Hybrid + Rerank</option>
              <option value="auto">Auto (advisor)</option>
            </select>
          </label>
          <label>
            Top K
            <input
              type="number"
              min={1}
              max={20}
              value={topK}
              onChange={(e) => setTopK(Number(e.target.value))}
            />
          </label>
          <label>
            Min conf
            <input
              type="number"
              min={0}
              max={1}
              step={0.05}
              value={minConf}
              onChange={(e) => setMinConf(Number(e.target.value))}
            />
          </label>
          <label>
            Dataset
            <select value={datasetFilter} onChange={(e) => setDatasetFilter(e.target.value)}>
              <option value="">All sources</option>
              {datasets.map((d) => (
                <option key={d.id} value={d.name}>
                  {d.name}
                </option>
              ))}
            </select>
          </label>
        </div>
        <div className="provider-actions">
          <button className="primary-button" disabled={busy || !query.trim()} onClick={runSearch}>
            {busy ? "Searching…" : "Run RAG search"}
          </button>
        </div>

        {results && (
          <div className="stack" style={{ gap: 10 }}>
            <p className="small muted">
              Mode: <b>{results.strategy}</b> · Vector index:{" "}
              <b>{results.used_vector_index ? "Yes" : "Live fallback"}</b> · {results.total_chunks}{" "}
              chunks · Filtered: {results.filtered_out_count} · {results.duration_ms} ms
            </p>
            {results.citations.length ? (
              results.citations.map((item) => (
                <div className="panel" key={item.citation_id} style={{ padding: 14 }}>
                  <div className="panel-heading" style={{ marginBottom: 4 }}>
                    <b>
                      #{item.rank} {item.dataset_name}/{item.table_name}
                      {item.heading ? ` · ${item.heading}` : ""}
                    </b>
                    <div className="provider-actions">
                      <span className="badge">
                        conf {(item.confidence * 100).toFixed(0)}% · score {item.score.toFixed(4)}
                      </span>
                      <button
                        className="secondary-button"
                        style={{ padding: "4px 10px", fontSize: 12 }}
                        onClick={() => verify(item.citation_id)}
                      >
                        Verify citation
                      </button>
                    </div>
                  </div>
                  <small className="muted">
                    {JSON.stringify(item.locator)}
                    {item.lexical_rank ? ` · lex #${item.lexical_rank} (${item.lexical_score?.toFixed(3)})` : ""}
                    {item.semantic_rank ? ` · sem #${item.semantic_rank} (${item.semantic_score?.toFixed(3)})` : ""}
                  </small>
                  <p style={{ margin: "6px 0 0", whiteSpace: "pre-wrap" }}>{item.excerpt}</p>
                </div>
              ))
            ) : (
              <p className="muted">No citations met the confidence threshold.</p>
            )}
          </div>
        )}

        {!!verifiedCitation && (
          <div className="panel" style={{ background: "var(--accent-soft)" }}>
            <h3 style={{ marginTop: 0 }}>Verified citation audit</h3>
            <pre style={{ overflow: "auto", maxHeight: 240, margin: 0 }}>
              {JSON.stringify(verifiedCitation, null, 2)}
            </pre>
          </div>
        )}
      </section>

      <div className="panel stack" style={{ gap: 10 }}>
        <div className="panel-heading" style={{ marginBottom: 0 }}>
          <b>Document Embedding Status</b>
          <span className="badge">{docStatuses.length} sources</span>
        </div>
        <div className="table-wrap">
          <table className="studio-table">
            <thead>
              <tr>
                <th>Document</th>
                <th>Status</th>
                <th>Chunks</th>
                <th>Embedder / Chunking</th>
                <th>Owned by RAG(s)</th>
              </tr>
            </thead>
            <tbody>
              {docStatuses.map((ds) => {
                const cls =
                  ds.status === "embedded"
                    ? ""
                    : ds.status === "failed"
                      ? "failed"
                      : ds.status === "tabular_only"
                        ? "not-configured"
                        : "draft";
                return (
                  <tr key={ds.dataset_id}>
                    <td>
                      <b>{ds.dataset_name}</b>{" "}
                      <span className="xs muted">v{ds.current_version}</span>
                    </td>
                    <td>
                      <span className={`status ${cls}`}>
                        {ds.status === "building" ? "IN PROGRESS…" : ds.status.replace("_", " ").toUpperCase()}
                      </span>
                    </td>
                    <td>{ds.chunk_count || "—"}</td>
                    <td>
                      {ds.embedding_model
                        ? `${ds.embedding_provider}/${ds.embedding_model} (${ds.chunking_strategy})`
                        : "—"}
                    </td>
                    <td>{ds.rag_names.length ? ds.rag_names.join(", ") : "—"}</td>
                  </tr>
                );
              })}
              {docStatuses.length === 0 && (
                <tr>
                  <td colSpan={5} className="muted">
                    No sources indexed yet. Upload files or click Create synthetic demo in Data Sources.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}

export function ContentHubPanel({
  token,
  workspaceId,
  role,
}: {
  token: string;
  workspaceId: string;
  role?: string;
}) {
  const allowWrite = canWrite(role);
  const allowReview = canReview(role);
  const root = `/workspaces/${workspaceId}`;
  const [graph, setGraph] = useState<{
    nodes: Record<string, unknown>[];
    relationships: Record<string, unknown>[];
  } | null>(null);
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");

  async function load() {
    setGraph(await api(`${root}/schema-graph`, {}, token));
  }

  useEffect(() => {
    load().catch((e: Error) => setError(e.message));
  }, [workspaceId, token]);

  async function discover() {
    setStatus("Discovering relationships…");
    setError("");
    try {
      await api(`${root}/relationships/discover`, { method: "POST" }, token);
      await load();
      setStatus("Discovery complete.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Discovery failed");
    }
  }

  async function review(id: string, decision: "approve" | "reject") {
    try {
      await api(
        `${root}/relationships/${id}/review`,
        { method: "POST", body: JSON.stringify({ decision }) },
        token,
      );
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Review failed");
    }
  }

  return (
    <div className="stack" style={{ gap: 18 }}>
      <div className="page-header" style={{ marginBottom: 4 }}>
        <div>
          <p className="eyebrow">SCHEMA</p>
          <h1>Content Hub</h1>
          <p className="muted">
            Inspect active tables (including SQLite Employee DB &amp; Excel sheets), candidate
            joins, and approve or reject relationships.
          </p>
        </div>
        {allowWrite && (
          <button className="primary-button" onClick={discover}>
            Discover relationships
          </button>
        )}
      </div>
      {status && <p className="success">{status}</p>}
      {error && <p className="error">{error}</p>}
      <div className="metric-grid" style={{ marginBottom: 0 }}>
        <div className="metric">
          <span className="muted small">Active tables</span>
          <strong>{graph?.nodes.length ?? 0}</strong>
        </div>
        <div className="metric">
          <span className="muted small">Relationships</span>
          <strong>{graph?.relationships.length ?? 0}</strong>
        </div>
      </div>
      <section className="panel">
        <h3>Relationships</h3>
        {graph?.relationships.length ? (
          graph.relationships.map((rel) => (
            <div className="source-row" key={String(rel.id)}>
              <div>
                <b>
                  {String(rel.from_table_name ?? rel.from_table_id)}.
                  {JSON.stringify(rel.from_columns)} →{" "}
                  {String(rel.to_table_name ?? rel.to_table_id)}.{JSON.stringify(rel.to_columns)}
                </b>
                <small>
                  cardinality: {String(rel.cardinality)} · score:{" "}
                  {Number(rel.score ?? 0).toFixed(2)} · status: {String(rel.status)}
                </small>
              </div>
              {allowReview ? (
                <div className="provider-actions">
                  <button
                    className="secondary-button"
                    onClick={() => review(String(rel.id), "approve")}
                  >
                    Approve
                  </button>
                  <button
                    className="secondary-button"
                    onClick={() => review(String(rel.id), "reject")}
                  >
                    Reject
                  </button>
                </div>
              ) : (
                <span className="status">{String(rel.status)}</span>
              )}
            </div>
          ))
        ) : (
          <p className="muted">
            No candidate relationships yet. Seed the synthetic demo or upload related tables.
          </p>
        )}
      </section>
    </div>
  );
}

type WorkflowStepDraft = {
  name: string;
  type: "retrieval_search" | "analytics_plan" | "sql_parity" | "llm_summarize";
  config: Record<string, unknown>;
};

export function WorkflowsPanel({
  token,
  workspaceId,
  role,
}: {
  token: string;
  workspaceId: string;
  role?: string;
}) {
  const allowWrite = canWrite(role);
  const root = `/workspaces/${workspaceId}/workflows`;
  const [items, setItems] = useState<
    {
      id: string;
      name: string;
      description?: string;
      steps: WorkflowStepDraft[];
      schedule_interval_minutes?: number | null;
      next_run_at?: string | null;
    }[]
  >([]);
  const [name, setName] = useState("Policy & Spend Pipeline");
  const [description, setDescription] = useState("Hybrid RAG lookup followed by optional summary");
  const [steps, setSteps] = useState<WorkflowStepDraft[]>([
    {
      name: "rag_lookup",
      type: "retrieval_search",
      config: { strategy: "hybrid", top_k: 4, query: "vendor spend policy" },
    },
  ]);
  const [queryInput, setQueryInput] = useState("Redwood Consulting approval threshold");
  const [runOut, setRunOut] = useState<unknown>(null);
  const [historyOut, setHistoryOut] = useState<unknown[] | null>(null);
  const [error, setError] = useState("");
  const [status, setStatus] = useState("");

  async function load() {
    setItems(await api(`${root}`, {}, token));
  }

  useEffect(() => {
    load().catch((e: Error) => setError(e.message));
  }, [workspaceId, token]);

  async function create() {
    if (!name.trim() || steps.length === 0) return;
    setError("");
    try {
      await api(
        `${root}`,
        { method: "POST", body: JSON.stringify({ name, description, steps }) },
        token,
      );
      setStatus(`Saved workflow "${name}".`);
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Create failed");
    }
  }

  async function run(id: string) {
    setError("");
    setStatus("Running workflow…");
    try {
      const res = await api<{ status: string }>(
        `${root}/${id}/run`,
        { method: "POST", body: JSON.stringify({ inputs: { query: queryInput } }) },
        token,
      );
      setRunOut(res);
      setStatus(`Workflow run ${res.status}.`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Run failed");
      setStatus("");
    }
  }

  async function viewHistory(id: string) {
    try {
      setHistoryOut(await api(`${root}/${id}/runs`, {}, token));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load run history");
    }
  }

  async function remove(id: string) {
    try {
      await api(`${root}/${id}`, { method: "DELETE" }, token);
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Delete failed");
    }
  }

  async function updateSchedule(id: string, intervalMinutes: number | null) {
    try {
      await api(
        `${root}/${id}/schedule`,
        { method: "PUT", body: JSON.stringify({ interval_minutes: intervalMinutes }) },
        token,
      );
      setStatus(intervalMinutes ? `Scheduled every ${intervalMinutes} min.` : "Schedule disabled.");
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Schedule update failed");
    }
  }

  return (
    <div className="stack" style={{ gap: 18 }}>
      <div className="page-header" style={{ marginBottom: 4 }}>
        <div>
          <p className="eyebrow">AUTOMATION</p>
          <h1>Workflows</h1>
          <p className="muted">
            Compose multi-step pipelines chaining RAG search, Pandas analytics, DuckDB SQL parity,
            and LLM summaries.
          </p>
        </div>
      </div>
      {status && <p className="success">{status}</p>}
      {error && <p className="error">{error}</p>}

      {allowWrite ? (
        <section className="panel stack" style={{ gap: 12 }}>
          <h3>Build workflow</h3>
        <div style={{ display: "grid", gridTemplateColumns: "1fr 1.5fr", gap: 10 }}>
          <label>
            Workflow name
            <input value={name} onChange={(e) => setName(e.target.value)} />
          </label>
          <label>
            Description
            <input value={description} onChange={(e) => setDescription(e.target.value)} />
          </label>
        </div>
        {steps.map((step, index) => (
          <div
            key={index}
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(auto-fit, minmax(170px, 1fr))",
              gap: 10,
              alignItems: "end",
            }}
          >
            <label>
              Step {index + 1} name
              <input
                value={step.name}
                onChange={(e) =>
                  setSteps((cur) =>
                    cur.map((s, i) => (i === index ? { ...s, name: e.target.value } : s)),
                  )
                }
              />
            </label>
            <label>
              Step type
              <select
                value={step.type}
                onChange={(e) =>
                  setSteps((cur) =>
                    cur.map((s, i) =>
                      i === index
                        ? { ...s, type: e.target.value as WorkflowStepDraft["type"] }
                        : s,
                    ),
                  )
                }
              >
                <option value="retrieval_search">retrieval_search</option>
                <option value="analytics_plan">analytics_plan</option>
                <option value="sql_parity">sql_parity</option>
                <option value="llm_summarize">llm_summarize</option>
              </select>
            </label>
            <label>
              Config JSON
              <input
                value={JSON.stringify(step.config)}
                onChange={(e) => {
                  try {
                    const parsed = JSON.parse(e.target.value);
                    setSteps((cur) =>
                      cur.map((s, i) => (i === index ? { ...s, config: parsed } : s)),
                    );
                  } catch {}
                }}
              />
            </label>
            <button
              className="secondary-button"
              onClick={() => setSteps((cur) => cur.filter((_, i) => i !== index))}
            >
              Remove
            </button>
          </div>
        ))}
        <div className="provider-actions">
          <button
            className="secondary-button"
            onClick={() =>
              setSteps((cur) => [
                ...cur,
                {
                  name: `step_${cur.length + 1}`,
                  type: "llm_summarize",
                  config: { provider: "ollama", local_only: true },
                },
              ])
            }
          >
            + Add step
          </button>
          <button className="primary-button" onClick={create}>
            Save workflow
          </button>
        </div>
      </section>
      ) : (
        <div className="warn-banner">
          Read-only access (<b>viewer</b>). You can run existing workflows and inspect history, but
          cannot create, schedule, or delete workflows.
        </div>
      )}

      <section className="panel stack" style={{ gap: 10 }}>
        <h3>Saved workflows</h3>
        <label>
          Run input query
          <input value={queryInput} onChange={(e) => setQueryInput(e.target.value)} />
        </label>
        {items.length ? (
          items.map((wf) => (
            <div className="source-row" key={wf.id}>
              <div>
                <b>{wf.name}</b>
                <small>
                  {wf.description || ""} · {wf.steps.length} step(s):{" "}
                  {wf.steps.map((s) => s.type).join(" → ")}
                </small>
              </div>
              <div className="row-actions">
                {allowWrite && (
                  <select
                    style={{ width: 130, padding: "4px 6px", fontSize: 12 }}
                    value={wf.schedule_interval_minutes ?? ""}
                    onChange={(e) =>
                      updateSchedule(wf.id, e.target.value ? Number(e.target.value) : null)
                    }
                  >
                    <option value="">Schedule: Off</option>
                    <option value="60">Hourly</option>
                    <option value="360">Every 6h</option>
                    <option value="1440">Daily (nightly)</option>
                    <option value="10080">Weekly</option>
                  </select>
                )}
                <button className="primary-button btn-sm" onClick={() => run(wf.id)}>
                  Run
                </button>
                <button className="secondary-button btn-sm" onClick={() => viewHistory(wf.id)}>
                  History
                </button>
                {allowWrite && (
                  <button className="danger-button btn-sm" onClick={() => remove(wf.id)}>
                    Delete
                  </button>
                )}
              </div>
            </div>
          ))
        ) : (
          <p className="muted">
            No workflows yet. Save one above or seed the full synthetic demo in Data sources.
          </p>
        )}
        {!!runOut && (
          <pre style={{ overflow: "auto", maxHeight: 360 }}>
            {JSON.stringify(runOut, null, 2)}
          </pre>
        )}
        {historyOut && (
          <pre style={{ overflow: "auto", maxHeight: 260 }}>
            {JSON.stringify(historyOut, null, 2)}
          </pre>
        )}
      </section>
    </div>
  );
}

export function PlaygroundPanel({ token, workspaceId }: { token: string; workspaceId: string }) {
  const root = `/workspaces/${workspaceId}/analytics`;
  const [templates, setTemplates] = useState<{ label: string; plan: unknown }[]>([]);
  const [planText, setPlanText] = useState("");
  const [result, setResult] = useState<{
    dataset: string;
    source: string;
    columns: { name: string; type: string }[];
    rows: Record<string, unknown>[];
    row_count: number;
    duration_ms: number;
    sql?: string;
    parity?: { matches: boolean; compared_rows: number };
  } | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    api<{ label: string; plan: unknown }[]>(`${root}/templates`, {}, token)
      .then((list) => {
        setTemplates(list);
        if (list[0]) setPlanText(JSON.stringify(list[0].plan, null, 2));
      })
      .catch((e: Error) => setError(e.message));
  }, [workspaceId, token]);

  async function execute(mode: "execute" | "execute-sql") {
    setError("");
    try {
      const parsed = JSON.parse(planText);
      setResult(
        await api(`${root}/${mode}`, { method: "POST", body: JSON.stringify(parsed) }, token),
      );
    } catch (e) {
      setError(e instanceof Error ? e.message : "Execution failed");
    }
  }

  return (
    <div className="stack" style={{ gap: 18 }}>
      <div className="page-header" style={{ marginBottom: 0 }}>
        <div>
          <p className="eyebrow">ANALYTICS &amp; SQL ENGINE</p>
          <h1>Analytics &amp; SQL</h1>
          <p className="muted">
            Run allowlisted Pandas plans over SQLite Employee DB &amp; Excel spend tables and verify
            exact DuckDB SQL parity.
          </p>
        </div>
      </div>
      {error && <div className="error-banner">{error}</div>}
      <div className="split-studio">
        <section className="panel stack" style={{ gap: 12 }}>
          <label>
            Starter template
            <select
              onChange={(e) => {
                const tpl = templates[Number(e.target.value)];
                if (tpl) setPlanText(JSON.stringify(tpl.plan, null, 2));
              }}
            >
              {templates.map((t, i) => (
                <option key={t.label} value={i}>
                  {t.label}
                </option>
              ))}
            </select>
          </label>
          <textarea
            rows={14}
            value={planText}
            onChange={(e) => setPlanText(e.target.value)}
            style={{ fontFamily: "ui-monospace, monospace", fontSize: 12 }}
          />
          <div className="row-actions">
            <button className="secondary-button" onClick={() => execute("execute")}>
              Run Pandas
            </button>
            <button className="primary-button" onClick={() => execute("execute-sql")}>
              Run SQL Parity ✓
            </button>
          </div>
        </section>

        <section className="panel stack" style={{ gap: 12 }}>
          <div className="panel-heading" style={{ marginBottom: 0 }}>
            <h3>Query Result</h3>
            {result?.parity && (
              <span className="status">
                {result.parity.matches ? "Pandas = DuckDB Parity ✓" : "Mismatch"}
              </span>
            )}
          </div>
          {result ? (
            <>
              <p className="small muted">
                {result.dataset}.{result.source} · {result.row_count} row(s) · {result.duration_ms.toFixed(1)} ms
              </p>
              {result.sql && <pre className="sql-box">{result.sql}</pre>}
              <div className="table-wrap">
                <table className="studio-table">
                  <thead>
                    <tr>
                      {result.columns.map((c) => (
                        <th key={c.name}>{c.name}</th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {result.rows.map((row, ri) => (
                      <tr key={ri}>
                        {result.columns.map((c) => (
                          <td key={c.name}>{String(row[c.name] ?? "")}</td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          ) : (
            <p className="muted small">Choose a starter template and click Run SQL Parity to inspect verified results.</p>
          )}
        </section>
      </div>
    </div>
  );
}

export function RunsPanel({ token, workspaceId }: { token: string; workspaceId: string }) {
  const [data, setData] = useState<{
    workflow_runs: { id: string; workflow_id: string; status: string; duration_ms: number; created_at: string }[];
    rag_indexes: { id: string; embedding_provider: string; embedding_model: string; chunking_strategy: string; chunk_count: number; status: string; duration_ms: number }[];
    evaluations: { id: string; name: string; top_k: number; case_count: number; created_at: string }[];
    saved_results: { id: string; kind: string; status: string; created_at: string }[];
    security_events: { id: string; event_type: string; outcome: string; created_at: string }[];
  } | null>(null);
  const [metrics, setMetrics] = useState<{
    total_requests: number;
    rate_limited_requests: number;
    latency_p50_ms: number;
    latency_p95_ms: number;
    latency_p99_ms: number;
    cache: { hit_rate: number; backend: string };
  } | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    Promise.all([
      api(`/workspaces/${workspaceId}/runs`, {}, token),
      api(`/metrics/summary`, {}, token).catch(() => null),
    ])
      .then(([res, m]) => {
        setData(res as typeof data);
        setMetrics(m as typeof metrics);
      })
      .catch((e: Error) => setError(e.message));
  }, [workspaceId, token]);
  return (
    <div className="stack" style={{ gap: 18 }}>
      <div className="page-header" style={{ marginBottom: 0 }}>
        <div>
          <p className="eyebrow">OBSERVABILITY &amp; GOVERNANCE</p>
          <h1>Runs &amp; Audit</h1>
          <p className="muted">Prometheus latency percentiles, workflow runs, vector indexes, and exportable audit events.</p>
        </div>
      </div>
      {error && <div className="error-banner">{error}</div>}
      {metrics && (
        <div className="metric-grid" style={{ marginBottom: 0 }}>
          <div className="metric"><span className="label">Requests</span><strong>{metrics.total_requests}</strong><small>{metrics.rate_limited_requests} rate-limited (429)</small></div>
          <div className="metric"><span className="label">Latency p50</span><strong>{metrics.latency_p50_ms} ms</strong><small>median response</small></div>
          <div className="metric"><span className="label">Latency p95 / p99</span><strong>{metrics.latency_p95_ms} / {metrics.latency_p99_ms} ms</strong><small>/metrics Prometheus</small></div>
          <div className="metric"><span className="label">Cache hit rate</span><strong>{(metrics.cache.hit_rate * 100).toFixed(0)}%</strong><small>backend: {metrics.cache.backend}</small></div>
        </div>
      )}
      <section className="panel stack" style={{ gap: 10 }}>
        <div className="panel-heading" style={{ marginBottom: 0, flexWrap: "wrap" }}>
          <h3>RAG Vector Indexes</h3>
          <div className="row-actions">
            <button className="secondary-button btn-sm" disabled={!data?.rag_indexes.length} onClick={() => downloadCsv("rag-indexes.csv", data?.rag_indexes ?? [])}>Export CSV</button>
            <button className="secondary-button btn-sm" disabled={!data?.rag_indexes.length} onClick={() => downloadJson("rag-indexes.json", data?.rag_indexes ?? [])}>Export JSON</button>
          </div>
        </div>
        <div className="table-wrap">
          <table className="studio-table">
            <thead><tr><th>Provider / Model</th><th>Chunking</th><th>Chunks</th><th>Duration</th><th>Status</th></tr></thead>
            <tbody>
              {(data?.rag_indexes ?? []).map((i) => (
                <tr key={i.id}><td>{i.embedding_provider}/{i.embedding_model}</td><td>{i.chunking_strategy}</td><td>{i.chunk_count}</td><td>{i.duration_ms} ms</td><td><span className={`status ${i.status}`}>{i.status}</span></td></tr>
              ))}
              {!data?.rag_indexes.length && <tr><td colSpan={5} className="muted">No indexes built yet.</td></tr>}
            </tbody>
          </table>
        </div>
      </section>
      <section className="panel stack" style={{ gap: 10 }}>
        <div className="panel-heading" style={{ marginBottom: 0, flexWrap: "wrap" }}>
          <h3>Security Audit Events</h3>
          <div className="row-actions">
            <button className="secondary-button btn-sm" disabled={!data?.security_events.length} onClick={() => downloadCsv("security-events.csv", data?.security_events ?? [])}>Export CSV</button>
            <button className="secondary-button btn-sm" disabled={!data?.security_events.length} onClick={() => downloadJson("security-events.json", data?.security_events ?? [])}>Export JSON</button>
          </div>
        </div>
        <div className="table-wrap">
          <table className="studio-table">
            <thead><tr><th>Event</th><th>Outcome</th><th>Timestamp</th></tr></thead>
            <tbody>
              {(data?.security_events ?? []).map((ev) => (
                <tr key={ev.id}><td><code>{ev.event_type}</code></td><td><span className="status">{ev.outcome}</span></td><td>{new Date(ev.created_at).toLocaleString()}</td></tr>
              ))}
              {!data?.security_events.length && <tr><td colSpan={3} className="muted">No audit events recorded yet.</td></tr>}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}

export function SettingsPanel({
  token,
  workspaceId,
  workspaceName,
  role,
  currentUserId,
  onWorkspacesChanged,
}: {
  token: string;
  workspaceId: string;
  workspaceName?: string;
  role?: string;
  currentUserId?: string;
  onWorkspacesChanged?: () => void;
}) {
  const root = `/workspaces/${workspaceId}/members`;
  const activeRole = normalizeRole(role);
  const allowManage = canManageMembers(role);
  const allowDeleteWs = canDeleteWorkspace(role);
  const [members, setMembers] = useState<
    { user_id: string; email: string; full_name: string; role: string }[]
  >([]);
  const [wsNameDraft, setWsNameDraft] = useState(workspaceName ?? "");
  const [inviteEmail, setInviteEmail] = useState("");
  const [inviteRole, setInviteRole] = useState<"viewer" | "member" | "admin">("member");
  const [busyUserId, setBusyUserId] = useState<string | null>(null);
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");

  async function load() {
    setMembers(await api(root, {}, token));
  }

  useEffect(() => {
    setStatus("");
    setError("");
    setInviteEmail("");
    setWsNameDraft(workspaceName ?? "");
    load().catch((e: Error) => setError(e.message));
  }, [workspaceId, token, workspaceName]);

  async function renameWorkspace(e: React.FormEvent) {
    e.preventDefault();
    if (!wsNameDraft.trim()) return;
    setError("");
    setStatus("");
    try {
      await api(
        `/workspaces/${workspaceId}`,
        { method: "PATCH", body: JSON.stringify({ name: wsNameDraft.trim() }) },
        token,
      );
      setStatus("Workspace renamed.");
      onWorkspacesChanged?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not rename workspace");
    }
  }

  async function deleteWorkspace() {
    if (!window.confirm(`Permanently delete workspace "${workspaceName ?? workspaceId}"? This cannot be undone.`)) {
      return;
    }
    setError("");
    setStatus("");
    try {
      await api(`/workspaces/${workspaceId}`, { method: "DELETE" }, token);
      onWorkspacesChanged?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not delete workspace");
    }
  }

  async function addMember(e: React.FormEvent) {
    e.preventDefault();
    if (!inviteEmail.trim()) return;
    setError("");
    setStatus("");
    try {
      await api(
        root,
        {
          method: "POST",
          body: JSON.stringify({ email: inviteEmail.trim(), role: inviteRole }),
        },
        token,
      );
      setInviteEmail("");
      setStatus(`Added member as ${inviteRole}.`);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not add member");
    }
  }

  async function changeRole(userId: string, nextRole: string) {
    setBusyUserId(userId);
    setError("");
    setStatus("");
    try {
      await api(
        `${root}/${userId}`,
        { method: "PATCH", body: JSON.stringify({ role: nextRole }) },
        token,
      );
      setStatus(`Updated role to ${nextRole}.`);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Role update failed");
      await load().catch(() => undefined);
    } finally {
      setBusyUserId(null);
    }
  }

  async function removeMember(userId: string, memberName: string) {
    if (!window.confirm(`Remove ${memberName} from this workspace? Their access will be revoked immediately.`)) {
      return;
    }
    setBusyUserId(userId);
    setError("");
    setStatus("");
    try {
      await api(`${root}/${userId}`, { method: "DELETE" }, token);
      setStatus(`Removed ${memberName}. Access revoked immediately.`);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Remove failed");
    } finally {
      setBusyUserId(null);
    }
  }

  return (
    <div className="stack" style={{ gap: 18 }}>
      <div className="page-header" style={{ marginBottom: 4 }}>
        <div>
          <p className="eyebrow">ACCESS &amp; GOVERNANCE</p>
          <h1>Settings</h1>
          <p className="muted">
            Your active role in this workspace is <b>{activeRole}</b> — {ROLE_SUMMARY[activeRole]}
          </p>
        </div>
        <span className="status">{activeRole}</span>
      </div>
      {status && <div className="success-banner">{status}</div>}
      {error && <div className="error-banner">{error}</div>}

      {allowManage ? (
        <section className="panel stack" style={{ gap: 12 }}>
          <div>
            <h3>Invite &amp; Assign Role</h3>
            <p className="xs muted">
              The teammate must register first. Once added, they switch into this workspace from
              the top-left <b>WORKSPACE</b> menu and receive the assigned permissions immediately.
            </p>
          </div>
          <form onSubmit={addMember} className="row-actions">
            <input
              type="email"
              required
              style={{ flex: "1 1 240px" }}
              placeholder="teammate@company.com"
              value={inviteEmail}
              onChange={(e) => setInviteEmail(e.target.value)}
            />
            <select
              style={{ width: 140 }}
              value={inviteRole}
              onChange={(e) => setInviteRole(e.target.value as "viewer" | "member" | "admin")}
            >
              <option value="viewer">viewer</option>
              <option value="member">member</option>
              <option value="admin">admin</option>
            </select>
            <button className="primary-button" type="submit">
              Add Member
            </button>
          </form>
        </section>
      ) : (
        <div className="warn-banner">
          Only workspace <b>owners</b> and <b>admins</b> can invite members, change roles, or
          rename the workspace.
        </div>
      )}

      <section className="panel stack" style={{ gap: 6 }}>
        <h3>Members ({members.length})</h3>
        {members.map((m) => {
          const isSelf = Boolean(currentUserId && m.user_id === currentUserId);
          const modifiable = canModifyMember(activeRole, currentUserId, m.role, m.user_id);
          return (
            <div className="source-row" key={m.user_id}>
              <div>
                <b>
                  {m.full_name} {isSelf && <span className="xs muted">(you)</span>}
                </b>
                <small>{m.email}</small>
              </div>
              {modifiable ? (
                <div className="row-actions">
                  <select
                    style={{ width: 120, padding: "4px 8px", fontSize: 12 }}
                    disabled={busyUserId === m.user_id}
                    value={m.role}
                    onChange={(e) => changeRole(m.user_id, e.target.value)}
                  >
                    <option value="viewer">viewer</option>
                    <option value="member">member</option>
                    <option value="admin">admin</option>
                  </select>
                  <button
                    type="button"
                    className="danger-button btn-sm"
                    disabled={busyUserId === m.user_id}
                    onClick={() => removeMember(m.user_id, m.full_name)}
                  >
                    {busyUserId === m.user_id ? "…" : "Remove"}
                  </button>
                </div>
              ) : (
                <span className="status">{m.role}</span>
              )}
            </div>
          );
        })}
      </section>

      <section className="panel stack" style={{ gap: 10 }}>
        <h3>Role Permission Matrix</h3>
        <div className="table-wrap">
          <table className="studio-table">
            <thead>
              <tr>
                <th>Capability</th>
                <th>Viewer</th>
                <th>Member</th>
                <th>Admin</th>
                <th>Owner</th>
              </tr>
            </thead>
            <tbody>
              <tr><td>Read datasets, chat, search RAG, run analytics</td><td>✓</td><td>✓</td><td>✓</td><td>✓</td></tr>
              <tr><td>Upload data, build indexes, deploy agents, run evals</td><td>—</td><td>✓</td><td>✓</td><td>✓</td></tr>
              <tr><td>Delete datasets, approve joins &amp; versions</td><td>—</td><td>—</td><td>✓</td><td>✓</td></tr>
              <tr><td>View security audit logs &amp; clear workspace cache</td><td>—</td><td>—</td><td>✓</td><td>✓</td></tr>
              <tr><td>Manage viewer/member roles &amp; rename workspace</td><td>—</td><td>—</td><td>✓</td><td>✓</td></tr>
              <tr><td>Manage admin roles &amp; delete workspace</td><td>—</td><td>—</td><td>—</td><td>✓</td></tr>
            </tbody>
          </table>
        </div>
      </section>

      {allowManage && (
        <section className="panel stack" style={{ gap: 10 }}>
          <h3>Workspace Administration</h3>
          <form onSubmit={renameWorkspace} className="row-actions">
            <input
              style={{ flex: "1 1 240px" }}
              value={wsNameDraft}
              onChange={(e) => setWsNameDraft(e.target.value)}
            />
            <button type="submit" className="secondary-button">
              Rename Workspace
            </button>
            {allowDeleteWs && (
              <button type="button" className="danger-button" onClick={deleteWorkspace}>
                Delete Workspace
              </button>
            )}
          </form>
        </section>
      )}
    </div>
  );
}
