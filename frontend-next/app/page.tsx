"use client";

import { FormEvent, useEffect, useMemo, useState } from "react";
import { api, ApiError, Dataset, Workspace } from "../lib/api";
import { canWrite } from "../lib/rbac";
import { ChatPanel } from "./chat-panel";
import { DeploymentsPanel, DeploymentType } from "./deployments-panel";
import { EmbeddingStrategyPanel } from "./embedding-strategy-panel";
import { EvalSecurityPanel } from "./eval-security-panel";
import { ProviderPanel } from "./provider-panel";
import { SourceInspect, SourceUpload } from "./source-tools";
import {
  ContentHubPanel,
  KnowledgePanel,
  PlaygroundPanel,
  RunsPanel,
  SettingsPanel,
  WorkflowsPanel,
} from "./workspace-panels";

type Page =
  | "Overview"
  | "Chat"
  | "Deployments"
  | "Knowledge & RAG"
  | "Embedding Strategy"
  | "Analytics & SQL"
  | "Data Sources"
  | "Relationships"
  | "Workflows"
  | "Evaluations & Safety"
  | "Runs & Audit"
  | "Models & APIs"
  | "Settings";

const navigation: { group: string; items: { id: Page; icon: string }[] }[] = [
  {
    group: "Studio",
    items: [
      { id: "Overview", icon: "⌂" },
      { id: "Chat", icon: "✦" },
    ],
  },
  {
    group: "Deployments",
    items: [
      { id: "Deployments", icon: "◉" },
      { id: "Knowledge & RAG", icon: "◇" },
      { id: "Embedding Strategy", icon: "◈" },
      { id: "Analytics & SQL", icon: "△" },
    ],
  },
  {
    group: "Build",
    items: [
      { id: "Data Sources", icon: "⇧" },
      { id: "Relationships", icon: "☍" },
      { id: "Workflows", icon: "⌘" },
    ],
  },
  {
    group: "Operate",
    items: [
      { id: "Evaluations & Safety", icon: "⛨" },
      { id: "Runs & Audit", icon: "◷" },
      { id: "Models & APIs", icon: "◎" },
      { id: "Settings", icon: "⚙" },
    ],
  },
];

export default function HomePage() {
  const [token, setToken] = useState<string | null>(null);
  const [email, setEmail] = useState("");
  const [fullName, setFullName] = useState("");
  const [password, setPassword] = useState("");
  const [authMode, setAuthMode] = useState<"signin" | "signup">("signin");
  const [authError, setAuthError] = useState("");
  const [workspaces, setWorkspaces] = useState<Workspace[]>([]);
  const [workspaceError, setWorkspaceError] = useState("");
  const [workspaceLoading, setWorkspaceLoading] = useState(true);
  const [workspaceRetry, setWorkspaceRetry] = useState(0);
  const [workspaceId, setWorkspaceId] = useState("");
  const [currentUser, setCurrentUser] = useState<{
    id: string;
    email: string;
    full_name: string;
  } | null>(null);
  const [datasets, setDatasets] = useState<Dataset[]>([]);
  const [docStatuses, setDocStatuses] = useState<
    Record<string, { status: string; chunk_count: number; rag_names: string[]; embedding_model: string | null }>
  >({});
  const [deploymentCount, setDeploymentCount] = useState(0);
  const [workflowCount, setWorkflowCount] = useState(0);
  const [page, setPage] = useState<Page>("Overview");
  const [launchType, setLaunchType] = useState<DeploymentType | undefined>(undefined);
  const [demoBusy, setDemoBusy] = useState(false);
  const [demoStatus, setDemoStatus] = useState("");
  const [demoError, setDemoError] = useState("");
  const [theme, setTheme] = useState<"light" | "dark">("light");

  useEffect(() => {
    const activeTheme = document.documentElement.dataset.theme === "dark" ? "dark" : "light";
    setTheme(activeTheme);
    const stored = window.localStorage.getItem("mindweave_access_token");
    if (stored) setToken(stored);
  }, []);

  function toggleTheme() {
    const next = theme === "dark" ? "light" : "dark";
    setTheme(next);
    document.documentElement.dataset.theme = next;
    window.localStorage.setItem("mindweave_theme", next);
  }

  useEffect(() => {
    if (!token) return;
    let active = true;
    setWorkspaceLoading(true);
    setWorkspaceError("");
    Promise.all([
      api<Workspace[]>("/workspaces", {}, token),
      api<{ id: string; email: string; full_name: string }>("/auth/me", {}, token).catch(() => null),
    ])
      .then(([items, me]) => {
        if (!active) return;
        setWorkspaces(items);
        if (me) setCurrentUser(me);
        setWorkspaceId((current) =>
          items.some((item) => item.id === current) ? current : (items[0]?.id ?? ""),
        );
      })
      .catch((error: Error) => {
        if (!active) return;
        setWorkspaceError(error.message);
        if (error instanceof ApiError && error.status === 401) {
          window.localStorage.removeItem("mindweave_access_token");
          setToken(null);
          setWorkspaceId("");
          setWorkspaces([]);
          setAuthError(error.message);
        }
      })
      .finally(() => {
        if (active) setWorkspaceLoading(false);
      });
    return () => {
      active = false;
    };
  }, [token, workspaceRetry]);

  async function refreshSummary(wsId: string, tok: string) {
    const [ds, deps, wfs, statuses] = await Promise.all([
      api<Dataset[]>(`/workspaces/${wsId}/datasets`, {}, tok).catch(() => []),
      api<unknown[]>(`/workspaces/${wsId}/agents/deployed`, {}, tok).catch(() => []),
      api<unknown[]>(`/workspaces/${wsId}/workflows`, {}, tok).catch(() => []),
      api<{ dataset_id: string; status: string; chunk_count: number; rag_names: string[]; embedding_model: string | null }[]>(
        `/workspaces/${wsId}/retrieval/document-status`,
        {},
        tok,
      ).catch(() => []),
    ]);
    setDatasets(ds);
    setDeploymentCount(deps.length);
    setWorkflowCount(wfs.length);
    const map: Record<string, { status: string; chunk_count: number; rag_names: string[]; embedding_model: string | null }> = {};
    for (const s of statuses) map[s.dataset_id] = s;
    setDocStatuses(map);
  }

  useEffect(() => {
    if (!token || !workspaceId) return;
    refreshSummary(workspaceId, token);
  }, [token, workspaceId]);

  const workspace = useMemo(
    () => workspaces.find((item) => item.id === workspaceId),
    [workspaces, workspaceId],
  );

  async function login(event: FormEvent) {
    event.preventDefault();
    setAuthError("");
    try {
      const result = await api<{ access_token: string }>(
        authMode === "signin" ? "/auth/login" : "/auth/register",
        {
          method: "POST",
          body: JSON.stringify(
            authMode === "signin"
              ? { email, password }
              : { email, password, full_name: fullName },
          ),
        },
      );
      window.localStorage.setItem("mindweave_access_token", result.access_token);
      setToken(result.access_token);
    } catch (error) {
      setAuthError(error instanceof Error ? error.message : "Unable to sign in");
    }
  }

  async function seedFullDemo() {
    if (!token || !workspaceId || demoBusy) return;
    setDemoBusy(true);
    setDemoError("");
    setDemoStatus("Seeding SQL DB, Excel, Word, PDF, Markdown, RAG index, Workflows & 4 Deployments…");
    try {
      const seeded = await api<{
        created_datasets: string[];
        reused_datasets: string[];
        rag_chunk_count: number;
        seeded_workflows: string[];
        seeded_agents: string[];
      }>(`/workspaces/${workspaceId}/demo/seed`, { method: "POST" }, token);
      setDemoStatus(
        `Suite ready — ${seeded.created_datasets.length} new / ${seeded.reused_datasets.length} reused sources · ${seeded.rag_chunk_count} vector chunks · ${seeded.seeded_workflows.length} workflows · ${seeded.seeded_agents.length} deployments.`,
      );
      await refreshSummary(workspaceId, token);
    } catch (error) {
      setDemoError(error instanceof Error ? error.message : "Demo seeding failed");
      setDemoStatus("");
    } finally {
      setDemoBusy(false);
    }
  }

  function launchDeployment(type: DeploymentType) {
    setLaunchType(type);
    setPage("Deployments");
  }

  if (!token) {
    return (
      <main className="auth-shell">
        <section className="auth-card">
          <div className="brand-mark">
            <img src="/mindweave-logo.png" alt="MindWeave logo" />
          </div>
          <p className="eyebrow">MINDWEAVE AI STUDIO</p>
          <h1>Build, ground, and deploy AI.</h1>
          <p className="muted small">
            Enterprise workspace for RAG apps, custom agents, SQL/Excel analytics bots,
            and verifiable workflows.
          </p>
          <div className="auth-toggle">
            <button
              className={authMode === "signin" ? "selected" : ""}
              onClick={() => setAuthMode("signin")}
              type="button"
            >
              Sign in
            </button>
            <button
              className={authMode === "signup" ? "selected" : ""}
              onClick={() => setAuthMode("signup")}
              type="button"
            >
              Create account
            </button>
          </div>
          <form onSubmit={login} className="stack">
            {authMode === "signup" && (
              <label>
                Full name
                <input
                  value={fullName}
                  onChange={(e) => setFullName(e.target.value)}
                  autoComplete="name"
                  required
                />
              </label>
            )}
            <label>
              Email
              <input
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                type="email"
                autoComplete="email"
                required
              />
            </label>
            <label>
              Password
              <input
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                type="password"
                autoComplete={authMode === "signin" ? "current-password" : "new-password"}
                required
              />
            </label>
            {authError && <div className="error-banner">{authError}</div>}
            <button className="primary-button" type="submit">
              {authMode === "signin" ? "Sign in to Studio" : "Create workspace account"}
            </button>
          </form>
        </section>
      </main>
    );
  }

  return (
    <main className="app-shell">
      <aside className="sidebar">
        <div className="wordmark">
          <div className="wordmark-badge">
            <img src="/mindweave-logo.png" alt="MindWeave logo" />
          </div>
          <div>
            MindWeave
            <small>AI Studio</small>
          </div>
        </div>

        <div className="workspace-picker">
          <label>
            Workspace
            <select value={workspaceId} onChange={(e) => setWorkspaceId(e.target.value)}>
              {workspaces.map((item) => (
                <option value={item.id} key={item.id}>
                  {item.name} ({item.role})
                </option>
              ))}
            </select>
          </label>
        </div>

        <nav>
          {navigation.map((section) => (
            <div className="nav-section" key={section.group}>
              <span className="nav-label">{section.group}</span>
              {section.items.map((item) => (
                <button
                  key={item.id}
                  className={`nav-item ${page === item.id ? "active" : ""}`}
                  onClick={() => {
                    if (item.id === "Deployments") setLaunchType(undefined);
                    setPage(item.id);
                  }}
                >
                  <span className="nav-icon">{item.icon}</span>
                  <span>{item.id}</span>
                </button>
              ))}
            </div>
          ))}
        </nav>

        <div className="sidebar-bottom">
          <div className="user-chip">
            <span className="avatar">
              {(currentUser?.full_name || "MW")
                .split(" ")
                .map((p) => p[0])
                .join("")
                .slice(0, 2)
                .toUpperCase()}
            </span>
            <div style={{ minWidth: 0 }}>
              <b style={{ display: "block", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                {currentUser?.full_name ?? "Workspace user"}
              </b>
              <small style={{ textTransform: "uppercase", letterSpacing: "0.04em" }}>
                role: {workspace?.role ?? "viewer"}
              </small>
            </div>
          </div>
          <button
            className="nav-item"
            onClick={() => {
              window.localStorage.removeItem("mindweave_access_token");
              setToken(null);
            }}
          >
            <span className="nav-icon">↪</span>
            <span>Sign out</span>
          </button>
        </div>
      </aside>

      <section className="main-area">
        <header className="topbar">
          <div className="breadcrumb">
            <span>{workspace?.name ?? "Workspace"}</span>
            <span>/</span>
            <b>{page}</b>
          </div>
          <div className="topbar-right">
            <button
              type="button"
              className="secondary-button btn-sm"
              aria-label="Toggle color theme"
              onClick={toggleTheme}
            >
              {theme === "dark" ? "☀ Light" : "☾ Dark"}
            </button>
            <span className="status-pill">
              <span className="status-dot" />{" "}
              {canWrite(workspace?.role) ? "Local-first ready" : "Read-only (viewer)"}
            </span>
            {canWrite(workspace?.role) && (
              <button
                className="secondary-button btn-sm"
                onClick={() => {
                  setLaunchType(undefined);
                  setPage("Deployments");
                }}
              >
                + Deploy
              </button>
            )}
          </div>
        </header>

        <div className="content">
          {workspaceLoading ? (
            <p className="muted" role="status">Loading Studio workspace…</p>
          ) : !workspaceId ? (
            <div className="panel stack">
              <h2>Workspace unavailable</h2>
              <div className="error-banner">{workspaceError || "No workspace found."}</div>
              <div className="row-actions">
                <button className="primary-button" onClick={() => setWorkspaceRetry((v) => v + 1)}>
                  Retry
                </button>
                <button
                  className="secondary-button"
                  onClick={() => {
                    window.localStorage.removeItem("mindweave_access_token");
                    setToken(null);
                  }}
                >
                  Sign in again
                </button>
              </div>
            </div>
          ) : (
            <>
              {page === "Overview" && (
                <div className="stack" style={{ gap: 22 }}>
                  <div className="page-header" style={{ marginBottom: 0 }}>
                    <div>
                      <p className="eyebrow">AI FOUNDRY WORKSPACE</p>
                      <h1>{workspace?.name ?? "MindWeave Studio"}</h1>
                      <p className="muted">
                        Deploy RAG apps, custom agents, SQL/Excel analytics bots, or multi-tool
                        copilots—with live governance, citations, and DuckDB SQL parity.
                      </p>
                    </div>
                    <div className="row-actions">
                      {canWrite(workspace?.role) && (
                        <button
                          className="secondary-button"
                          disabled={demoBusy}
                          onClick={seedFullDemo}
                        >
                          {demoBusy ? "Seeding suite…" : "Seed synthetic demo suite"}
                        </button>
                      )}
                      <button className="primary-button" onClick={() => setPage("Chat")}>
                        Open Chat ✦
                      </button>
                    </div>
                  </div>

                  {demoStatus && <div className="success-banner">{demoStatus}</div>}
                  {demoError && <div className="error-banner">{demoError}</div>}

                  <div className="metric-grid" style={{ marginBottom: 0 }}>
                    <div className="metric">
                      <span className="label">Connected sources</span>
                      <strong>{datasets.length}</strong>
                      <small>SQL, Excel, Word, PDF, MD, CSV</small>
                    </div>
                    <div className="metric">
                      <span className="label">Active deployments</span>
                      <strong>{deploymentCount}</strong>
                      <small>RAG, Agents, SQL Bots, Hybrid</small>
                    </div>
                    <div className="metric">
                      <span className="label">Saved workflows</span>
                      <strong>{workflowCount}</strong>
                      <small>Multi-step RAG &amp; SQL parity</small>
                    </div>
                    <div className="metric">
                      <span className="label">Data boundary</span>
                      <strong>Protected</strong>
                      <small>Local-only enforcement active</small>
                    </div>
                  </div>

                  <div>
                    <h2 style={{ fontSize: 16, marginBottom: 12 }}>Deploy a capability</h2>
                    <div className="blueprint-grid" style={{ marginBottom: 0 }}>
                      <button className="blueprint-card" onClick={() => launchDeployment("rag")}>
                        <div className="blueprint-icon" style={{ background: "var(--teal-soft)", color: "var(--teal)" }}>◇</div>
                        <h3>Deploy RAG App</h3>
                        <p>Ground a chat experience on selected Word, PDF &amp; Markdown policies with Hybrid RRF.</p>
                        <span className="small" style={{ color: "var(--teal)", fontWeight: 700 }}>Configure RAG →</span>
                      </button>
                      <button className="blueprint-card" onClick={() => launchDeployment("agent")}>
                        <div className="blueprint-icon" style={{ background: "var(--primary-soft)", color: "var(--primary)" }}>◉</div>
                        <h3>Deploy Custom Agent</h3>
                        <p>Set a system prompt, pick your local or cloud model, tune temperature, and test live.</p>
                        <span className="small" style={{ color: "var(--primary)", fontWeight: 700 }}>Configure Agent →</span>
                      </button>
                      <button className="blueprint-card" onClick={() => launchDeployment("analytics")}>
                        <div className="blueprint-icon" style={{ background: "var(--indigo-soft)", color: "var(--indigo)" }}>△</div>
                        <h3>Deploy Analytics / SQL Bot</h3>
                        <p>Query SQLite Employee DB &amp; Excel spend sheets with verified Pandas + DuckDB SQL parity.</p>
                        <span className="small" style={{ color: "var(--indigo)", fontWeight: 700 }}>Configure SQL Bot →</span>
                      </button>
                      <button className="blueprint-card" onClick={() => launchDeployment("hybrid")}>
                        <div className="blueprint-icon" style={{ background: "var(--violet-soft)", color: "var(--violet)" }}>✦</div>
                        <h3>RAG + SQL + Tools Agent</h3>
                        <p>Combine policy citations, SQL tables, schema inspection &amp; tools in one copilot.</p>
                        <span className="small" style={{ color: "var(--violet)", fontWeight: 700 }}>Configure Copilot →</span>
                      </button>
                    </div>
                  </div>
                </div>
              )}

              {page === "Chat" && (
                <ChatPanel key={`${token}-${workspaceId}`} token={token} workspaceId={workspaceId} />
              )}

              {page === "Deployments" && (
                <DeploymentsPanel
                  token={token}
                  workspaceId={workspaceId}
                  datasets={datasets}
                  role={workspace?.role}
                  initialType={launchType}
                  initialMode={launchType ? "create" : "catalog"}
                />
              )}

              {page === "Knowledge & RAG" && (
                <KnowledgePanel datasets={datasets} token={token} workspaceId={workspaceId} />
              )}

              {page === "Embedding Strategy" && (
                <EmbeddingStrategyPanel token={token} workspaceId={workspaceId} />
              )}

              {page === "Analytics & SQL" && (
                <PlaygroundPanel token={token} workspaceId={workspaceId} />
              )}

              {page === "Data Sources" && (
                <div className="stack" style={{ gap: 18 }}>
                  <div className="page-header" style={{ marginBottom: 0 }}>
                    <div>
                      <p className="eyebrow">DATA PLANE</p>
                      <h1>Data Sources</h1>
                      <p className="muted">
                        Ingest SQL databases, Excel workbooks, Word docs, PDFs, Markdown runbooks, and CSVs.
                      </p>
                    </div>
                  </div>
                  {canWrite(workspace?.role) ? (
                    <>
                      <div className="upload-hero">
                        <h3>One-click Synthetic Enterprise Suite</h3>
                        <p className="small muted">
                          Seeds Employee SQLite DB, Spend Analytics Excel, Word Policy Doc (.docx), PDF Handbook,
                          Incident Runbook (.md), 4 linked CSVs, RAG Vector Index, 2 Workflows, 4 Deployments
                          (RAG App, Agent, SQL Bot, Hybrid Copilot), and a Six-Way Benchmark.
                        </p>
                        <div className="row-actions">
                          <button className="primary-button" disabled={demoBusy} onClick={seedFullDemo}>
                            {demoBusy ? "Seeding…" : "Create / Refresh Synthetic Demo"}
                          </button>
                        </div>
                        <p className="xs muted">
                          Samples:{" "}
                          {[
                            "employee_directory.sqlite",
                            "spend_analytics.xlsx",
                            "company_policies.docx",
                            "company_policies.pdf",
                            "incident_runbook.md",
                            "customers.csv",
                            "orders.csv",
                            "support_tickets.csv",
                            "vendors.csv",
                          ].map((filename) => (
                            <a style={{ marginRight: 10 }} href={`/demo/${filename}`} download key={filename}>
                              {filename}
                            </a>
                          ))}
                        </p>
                        {demoStatus && <div className="success-banner">{demoStatus}</div>}
                        {demoError && <div className="error-banner">{demoError}</div>}
                      </div>
                      <SourceUpload
                        token={token}
                        workspaceId={workspaceId}
                        refresh={() => refreshSummary(workspaceId, token)}
                      />
                    </>
                  ) : (
                    <div className="warn-banner">
                      Read-only access (<b>viewer</b>). You can inspect and search existing data
                      sources; contact a workspace admin to upload or modify data.
                    </div>
                  )}
                  <div className="panel">
                    <div className="panel-heading">
                      <h3>Connected sources ({datasets.length})</h3>
                    </div>
                    {datasets.length ? (
                      datasets.map((dataset) => {
                        const es = docStatuses[dataset.id];
                        const statusLabel =
                          es?.status === "embedded"
                            ? `EMBEDDED · ${es.chunk_count} chunks`
                            : es?.status === "stale"
                              ? "STALE"
                              : es?.status === "building"
                                ? "IN PROGRESS…"
                                : es?.status === "failed"
                                  ? "FAILED"
                                  : es?.status === "tabular_only"
                                    ? "TABULAR / SQL"
                                    : "NOT EMBEDDED";
                        const statusCls =
                          es?.status === "embedded"
                            ? ""
                            : es?.status === "failed"
                              ? "failed"
                              : es?.status === "tabular_only"
                                ? "not-configured"
                                : "draft";
                        return (
                          <div className="source-row" key={dataset.id}>
                            <div>
                              <b>{dataset.name}</b>
                              <small>
                                {dataset.description || `Version ${dataset.version}`}
                                {es?.rag_names?.length ? ` · RAGs: ${es.rag_names.join(", ")}` : ""}
                              </small>
                            </div>
                            <span className={`status ${statusCls}`}>{statusLabel}</span>
                            <SourceInspect dataset={dataset} token={token} workspaceId={workspaceId} />
                          </div>
                        );
                      })
                    ) : (
                      <p className="muted small">No data sources uploaded yet.</p>
                    )}
                  </div>
                </div>
              )}

              {page === "Relationships" && (
                <ContentHubPanel
                  token={token}
                  workspaceId={workspaceId}
                  role={workspace?.role}
                />
              )}

              {page === "Workflows" && (
                <WorkflowsPanel
                  token={token}
                  workspaceId={workspaceId}
                  role={workspace?.role}
                />
              )}

              {page === "Evaluations & Safety" && (
                <EvalSecurityPanel
                  token={token}
                  workspaceId={workspaceId}
                  role={workspace?.role}
                />
              )}

              {page === "Runs & Audit" && (
                <RunsPanel token={token} workspaceId={workspaceId} />
              )}

              {page === "Models & APIs" && (
                <ProviderPanel token={token} workspaceId={workspaceId} />
              )}

              {page === "Settings" && (
                <SettingsPanel
                  token={token}
                  workspaceId={workspaceId}
                  workspaceName={workspace?.name ?? ""}
                  role={workspace?.role}
                  currentUserId={currentUser?.id}
                  onWorkspacesChanged={() => setWorkspaceRetry((v) => v + 1)}
                />
              )}
            </>
          )}
        </div>
      </section>
    </main>
  );
}
