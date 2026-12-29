"use client";

import { FormEvent, useEffect, useMemo, useState } from "react";
import { api, Dataset, Workspace } from "../lib/api";

type Page =
  | "Home"
  | "Chat"
  | "Content Hub"
  | "Knowledge"
  | "Data sources"
  | "Agents"
  | "Workflows"
  | "Playground"
  | "Runs"
  | "Models & APIs"
  | "Settings";

type Message = { role: "user" | "assistant"; content: string };

const navigation: { group: string; items: Page[] }[] = [
  { group: "Workspace", items: ["Home", "Chat", "Content Hub", "Knowledge"] },
  { group: "Build", items: ["Data sources", "Agents", "Workflows", "Playground"] },
  { group: "Operate", items: ["Runs", "Models & APIs", "Settings"] },
];

const icons: Record<Page, string> = {
  Home: "⌂",
  Chat: "✦",
  "Content Hub": "▦",
  Knowledge: "◇",
  "Data sources": "⇧",
  Agents: "◉",
  Workflows: "⌘",
  Playground: "△",
  Runs: "◷",
  "Models & APIs": "◎",
  Settings: "⚙",
};

export default function Page() {
  const [token, setToken] = useState<string | null>(null);
  const [email, setEmail] = useState("");
  const [fullName, setFullName] = useState("");
  const [password, setPassword] = useState("");
  const [authMode, setAuthMode] = useState<"signin" | "signup">("signin");
  const [authError, setAuthError] = useState("");
  const [workspaces, setWorkspaces] = useState<Workspace[]>([]);
  const [workspaceId, setWorkspaceId] = useState("");
  const [datasets, setDatasets] = useState<Dataset[]>([]);
  const [page, setPage] = useState<Page>("Home");
  const [messages, setMessages] = useState<Message[]>([]);
  const [prompt, setPrompt] = useState("");
  const [demoBusy, setDemoBusy] = useState(false);
  const [demoStatus, setDemoStatus] = useState("");
  const [demoError, setDemoError] = useState("");

  useEffect(() => {
    const stored = window.localStorage.getItem("mindweave_access_token");
    if (stored) setToken(stored);
  }, []);

  useEffect(() => {
    if (!token) return;
    api<Workspace[]>("/workspaces", {}, token)
      .then((items) => {
        setWorkspaces(items);
        if (!workspaceId && items[0]) setWorkspaceId(items[0].id);
      })
      .catch((error: Error) => setAuthError(error.message));
  }, [token, workspaceId]);

  useEffect(() => {
    if (!token || !workspaceId) return;
    api<Dataset[]>(`/workspaces/${workspaceId}/datasets`, {}, token)
      .then(setDatasets)
      .catch(() => setDatasets([]));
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

  function submitChat(event: FormEvent) {
    event.preventDefault();
    if (!prompt.trim()) return;
    const question = prompt.trim();
    setMessages((current) => [
      ...current,
      { role: "user", content: question },
      {
        role: "assistant",
        content:
          "Chat execution is being connected to the provider gateway. The new interface is ready for streaming answers, citations, and persistent threads.",
      },
    ]);
    setPrompt("");
  }

  if (!token) {
    return (
      <main className="auth-shell">
        <section className="auth-card">
          <div className="brand-mark">◈</div>
          <p className="eyebrow">CONNECTED KNOWLEDGE</p>
          <h1>Think across your workspace.</h1>
          <p className="muted">
            MindWeave brings documents, data, relationships, and agents into one
            reviewable workspace.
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
                  onChange={(event) => setFullName(event.target.value)}
                  autoComplete="name"
                  required
                />
              </label>
            )}
            <label>
              Email
              <input
                value={email}
                onChange={(event) => setEmail(event.target.value)}
                type="email"
                autoComplete="email"
                required
              />
            </label>
            <label>
              Password
              <input
                value={password}
                onChange={(event) => setPassword(event.target.value)}
                type="password"
                autoComplete={authMode === "signin" ? "current-password" : "new-password"}
                required
              />
            </label>
            {authError && <p className="error">{authError}</p>}
            <button className="primary-button" type="submit">
              {authMode === "signin" ? "Sign in" : "Create account"}
            </button>
          </form>
        </section>
      </main>
    );
  }

  return (
    <main className="app-shell">
      <aside className="sidebar">
        <div className="wordmark"><span>◈</span> MindWeave</div>
        <div className="workspace-picker">
          <span className="muted small">WORKSPACE</span>
          <select value={workspaceId} onChange={(event) => setWorkspaceId(event.target.value)}>
            {workspaces.map((item) => <option value={item.id} key={item.id}>{item.name}</option>)}
          </select>
        </div>
        <nav>
          {navigation.map((section) => (
            <div className="nav-section" key={section.group}>
              <span className="nav-label">{section.group}</span>
              {section.items.map((item) => (
                <button className={`nav-item ${page === item ? "active" : ""}`} key={item} onClick={() => setPage(item)}>
                  <span>{icons[item]}</span>{item}
                </button>
              ))}
            </div>
          ))}
        </nav>
        <div className="sidebar-bottom">
          <div className="user-chip"><span className="avatar">MW</span><span><b>{workspace?.role ?? "member"}</b><small>Local workspace</small></span></div>
          <button className="nav-item" onClick={() => { window.localStorage.removeItem("mindweave_access_token"); setToken(null); }}>↪ Sign out</button>
        </div>
      </aside>
      <section className="main-area">
        <header className="topbar">
          <div><span className="status-dot" /> Local workspace connected</div>
          <div className="top-actions"><button className="icon-button">?</button><button className="icon-button">⌘ K</button></div>
        </header>
        <div className="content">
          {page === "Home" && <Home workspace={workspace} datasets={datasets} onNavigate={setPage} />}
          {page === "Chat" && <Chat messages={messages} prompt={prompt} setPrompt={setPrompt} submit={submitChat} />}
          {page === "Knowledge" && <Knowledge datasets={datasets} />}
          {page === "Data sources" && (
            <DataSources
              datasets={datasets}
              token={token}
              workspaceId={workspaceId}
              demoBusy={demoBusy}
              demoStatus={demoStatus}
              demoError={demoError}
              loadDemo={async () => {
                if (!token || !workspaceId) return;
                setDemoBusy(true);
                setDemoError("");
                setDemoStatus("Creating demo sources...");
                try {
                  const demoFiles = [
                    ["Demo customers", "customers.csv"],
                    ["Demo orders", "orders.csv"],
                    ["Demo support tickets", "support_tickets.csv"],
                    ["Demo vendors", "vendors.csv"],
                    ["Vendor spend and employees", "vendor_spend_and_employees.xlsx"],
                    ["Company policies", "company_policies.pdf"],
                  ] as const;
                  for (const [name, filename] of demoFiles) {
                    setDemoStatus(`Uploading ${filename}...`);
                    const dataset = await api<Dataset>("/workspaces/" + workspaceId + "/datasets", {
                      method: "POST",
                      body: JSON.stringify({
                        name,
                        description: "MindWeave synthetic demo source",
                      }),
                    }, token);
                    const fileResponse = await fetch(`/demo/${filename}`);
                    if (!fileResponse.ok) throw new Error(`Could not load ${filename}`);
                    const form = new FormData();
                    form.append("file", new File([await fileResponse.blob()], filename));
                    await api(
                      `/workspaces/${workspaceId}/datasets/${dataset.id}/versions`,
                      { method: "POST", body: form },
                      token,
                    );
                  }
                  setDemoStatus("Demo workspace created. Six synthetic sources are ready.");
                  setDatasets(await api<Dataset[]>(`/workspaces/${workspaceId}/datasets`, {}, token));
                } catch (error) {
                  setDemoError(error instanceof Error ? error.message : "Demo creation failed");
                  setDemoStatus("");
                } finally {
                  setDemoBusy(false);
                }
              }}
            />
          )}
          {page === "Content Hub" && <SimplePage title="Content Hub" description="Understand the structure and relationships inside your workspace." cards={["Schema overview", "Relationships", "Join paths"]} />}
          {page === "Agents" && <SimplePage title="Agents" description="Plan safe, policy-aware tasks across your workspace." cards={["Route a task", "Tool contracts", "Execution policy"]} />}
          {page === "Workflows" && <SimplePage title="Workflows" description="Compose repeatable knowledge and data operations." cards={["Workflow builder", "Triggers", "Scheduled runs"]} />}
          {page === "Playground" && <SimplePage title="Playground" description="Explore analytics plans and deterministic SQL results." cards={["Analytics plan", "SQL parity", "Result preview"]} />}
          {page === "Runs" && <SimplePage title="Runs" description="Review conversations, agent runs, and audit activity." cards={["Recent activity", "Saved results", "Security events"]} />}
          {page === "Models & APIs" && <SimplePage title="Models & APIs" description="Configure local and hosted model providers." cards={["Ollama", "Groq", "Google AI Studio", "Hugging Face Hub"]} />}
          {page === "Settings" && <SimplePage title="Settings" description="Manage workspace preferences and access." cards={["Workspace", "Members", "Preferences"]} />}
        </div>
      </section>
    </main>
  );
}

function Home({ workspace, datasets, onNavigate }: { workspace?: Workspace; datasets: Dataset[]; onNavigate: (page: Page) => void }) {
  return <><PageHeader title={`Welcome to ${workspace?.name ?? "your workspace"}`} description="A clear place to ask, explore, and act on your connected knowledge." />
    <div className="metric-grid"><Metric label="Data sources" value={datasets.length.toString()} /><Metric label="Knowledge status" value={datasets.length ? "Ready" : "Empty"} /><Metric label="Active mode" value="Local" /><Metric label="Privacy" value="Protected" /></div>
    <h2>Start with a task</h2><div className="card-grid three">
      <ActionCard icon="✦" title="Ask your workspace" text="Start a conversation with citations and retained context." action="Open chat" onClick={() => onNavigate("Chat")} />
      <ActionCard icon="⇧" title="Connect knowledge" text="Upload a CSV, workbook, or policy document." action="Open data sources" onClick={() => onNavigate("Data sources")} />
      <ActionCard icon="△" title="Analyze data" text="Build a validated analytics plan over approved sources." action="Open playground" onClick={() => onNavigate("Playground")} />
    </div>
    <h2>Workspace overview</h2><div className="panel"><div className="panel-heading"><b>What MindWeave connects</b><span className="badge">Local-first</span></div><p className="muted">Documents, spreadsheets, relationships, retrieval, analytics, and agents—kept reviewable at every step.</p></div>
  </>;
}

function Chat({ messages, prompt, setPrompt, submit }: { messages: Message[]; prompt: string; setPrompt: (value: string) => void; submit: (event: FormEvent) => void }) {
  return <div className="chat-page"><PageHeader title="Chat" description="Ask questions across your workspace and keep the reasoning trail." /><div className="chat-layout"><div className="chat-window">{messages.length === 0 ? <div className="empty-chat"><div className="sparkle">✦</div><h2>What would you like to know?</h2><p className="muted">Ask about policies, customers, spend, employees, or connected sources.</p><div className="suggestions"><button>Summarize vendor spend</button><button>Find authentication policies</button><button>Show high-priority tickets</button></div></div> : messages.map((message, index) => <div className={`message ${message.role}`} key={`${message.role}-${index}`}><span className="message-avatar">{message.role === "user" ? "You" : "MW"}</span><div><b>{message.role === "user" ? "You" : "MindWeave"}</b><p>{message.content}</p>{message.role === "assistant" && <small className="citation-note">Citations will appear here with the connected provider.</small>}</div></div>)}</div><form className="chat-composer" onSubmit={submit}><textarea value={prompt} onChange={(event) => setPrompt(event.target.value)} placeholder="Ask anything about your workspace..." rows={2} /><div className="composer-footer"><span className="muted small">Local retrieval · Provider configured in Models & APIs</span><button className="primary-button" type="submit">Send&nbsp; ↑</button></div></form></div></div>;
}

function Knowledge({ datasets }: { datasets: Dataset[] }) {
  return <><PageHeader title="Knowledge" description="Searchable sources, indexed content, and citation-ready context." /><div className="panel"><div className="panel-heading"><b>Connected sources</b><span className="badge">{datasets.length} sources</span></div>{datasets.length ? <div className="source-list">{datasets.map((dataset) => <div className="source-row" key={dataset.id}><span className="source-icon">▦</span><div><b>{dataset.name}</b><small>{dataset.description || "No description"}</small></div><span className="status">{dataset.status}</span></div>)}</div> : <p className="muted">Upload sources to start building workspace knowledge.</p>}</div></>;
}

function DataSources({
  datasets,
  token,
  workspaceId,
  demoBusy,
  demoStatus,
  demoError,
  loadDemo,
}: {
  datasets: Dataset[];
  token: string;
  workspaceId: string;
  demoBusy: boolean;
  demoStatus: string;
  demoError: string;
  loadDemo: () => Promise<void>;
}) {
  return <><PageHeader title="Data sources" description="Bring files into MindWeave and inspect their profiles before use." /><div className="upload-hero"><div className="upload-icon">⇧</div><h2>Add a source</h2><p className="muted">CSV, XLSX, and PDF are supported. Files are processed locally.</p><div className="hero-actions"><button className="primary-button">Choose files</button><button className="secondary-button" disabled={demoBusy || !token || !workspaceId} onClick={loadDemo}>{demoBusy ? "Creating demo..." : "Create synthetic demo"}</button></div><p className="small muted">The demo includes customers, orders, tickets, vendors, vendor spend, employees, and policy documents.</p>{demoStatus && <p className="success">{demoStatus}</p>}{demoError && <p className="error">{demoError}</p>}</div><div className="panel"><div className="panel-heading"><b>Sources in this workspace</b></div>{datasets.length ? datasets.map((dataset) => <div className="source-row" key={dataset.id}><span className="source-icon">▦</span><div><b>{dataset.name}</b><small>Version {dataset.version} · {dataset.status}</small></div><button className="secondary-button" onClick={() => alert(`Dataset ${dataset.name} is available through the Knowledge and Content Hub pages.`)}>Inspect</button></div>) : <p className="muted">No sources yet. Create the synthetic demo to test the full ingestion flow.</p>}</div></>;
}

function SimplePage({ title, description, cards }: { title: string; description: string; cards: string[] }) {
  return <><PageHeader title={title} description={description} /><div className="card-grid three">{cards.map((card) => <div className="panel feature-card" key={card}><div className="feature-placeholder">◇</div><h3>{card}</h3><p className="muted">This workspace surface is connected to the existing backend contracts and ready for the next interaction.</p><button className="secondary-button">Open</button></div>)}</div></>;
}

function PageHeader({ title, description }: { title: string; description: string }) {
  return <div className="page-header"><div><p className="eyebrow">WORKSPACE</p><h1>{title}</h1><p className="muted">{description}</p></div><button className="secondary-button">⌘ K&nbsp; Command menu</button></div>;
}

function Metric({ label, value }: { label: string; value: string }) {
  return <div className="metric"><span className="muted small">{label}</span><strong>{value}</strong></div>;
}

function ActionCard({ icon, title, text, action, onClick }: { icon: string; title: string; text: string; action: string; onClick: () => void }) {
  return <div className="panel action-card"><span className="feature-icon">{icon}</span><h3>{title}</h3><p className="muted">{text}</p><button className="secondary-button" onClick={onClick}>{action} →</button></div>;
}
