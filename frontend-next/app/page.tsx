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
type Provider = {
  provider: "ollama" | "groq" | "google" | "huggingface";
  configured: boolean;
  enabled: boolean;
  model: string;
  base_url: string;
  requires_api_key: boolean;
  models: string[];
};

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
  const [threadId, setThreadId] = useState<string | null>(null);
  const [chatBusy, setChatBusy] = useState(false);
  const [chatError, setChatError] = useState("");
  const [chatProvider, setChatProvider] = useState<Provider["provider"]>("ollama");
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

  async function submitChat(event: FormEvent) {
    event.preventDefault();
    if (!prompt.trim() || !token || !workspaceId || chatBusy) return;
    const question = prompt.trim();
    setChatError("");
    setChatBusy(true);
    setMessages((current) => [
      ...current,
      { role: "user", content: question },
    ]);
    setPrompt("");
    try {
      const response = await api<{
        thread_id: string;
        content: string;
        provider: string;
        model: string;
      }>(
        `/workspaces/${workspaceId}/chat`,
        {
          method: "POST",
          body: JSON.stringify({
            message: question,
            thread_id: threadId,
            provider: chatProvider,
            local_only: chatProvider === "ollama",
            include_context: true,
          }),
        },
        token,
      );
      setThreadId(response.thread_id);
      setMessages((current) => [
        ...current,
        {
          role: "assistant",
          content: `${response.content}\n\n_${response.provider} · ${response.model}_`,
        },
      ]);
    } catch (error) {
      setChatError(error instanceof Error ? error.message : "Chat request failed");
    } finally {
      setChatBusy(false);
    }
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
          {page === "Chat" && <Chat messages={messages} prompt={prompt} setPrompt={setPrompt} submit={submitChat} busy={chatBusy} error={chatError} provider={chatProvider} setProvider={setChatProvider} />}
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
          {page === "Models & APIs" && <Models token={token} workspaceId={workspaceId} />}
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

function Chat({ messages, prompt, setPrompt, submit, busy, error, provider, setProvider }: { messages: Message[]; prompt: string; setPrompt: (value: string) => void; submit: (event: FormEvent) => void; busy: boolean; error: string; provider: Provider["provider"]; setProvider: (provider: Provider["provider"]) => void }) {
  const suggestions = ["Summarize vendor spend", "Find authentication policies", "Show high-priority tickets"];
  return <div className="chat-page"><PageHeader title="Chat" description="Ask questions across your workspace and keep the reasoning trail." /><div className="chat-layout"><div className="chat-window">{messages.length === 0 ? <div className="empty-chat"><div className="sparkle">✦</div><h2>What would you like to know?</h2><p className="muted">Ask about policies, customers, spend, employees, or connected sources.</p><div className="suggestions">{suggestions.map((item) => <button key={item} onClick={() => setPrompt(item)}>{item}</button>)}</div></div> : messages.map((message, index) => <div className={`message ${message.role}`} key={`${message.role}-${index}`}><span className="message-avatar">{message.role === "user" ? "You" : "MW"}</span><div><b>{message.role === "user" ? "You" : "MindWeave"}</b><p>{message.content}</p>{message.role === "assistant" && <small className="citation-note">Retrieved citations are included in the response context.</small>}</div></div>)}{busy && <p className="muted chat-loading">MindWeave is retrieving context and thinking…</p>}{error && <p className="error">{error}</p>}</div><form className="chat-composer" onSubmit={submit}><textarea value={prompt} onChange={(event) => setPrompt(event.target.value)} placeholder="Ask anything about your workspace..." rows={2} /><div className="composer-footer"><label className="chat-provider">Provider<select value={provider} onChange={(event) => setProvider(event.target.value as Provider["provider"])}><option value="ollama">Ollama</option><option value="groq">Groq</option><option value="google">Google AI Studio</option><option value="huggingface">Hugging Face</option></select></label><button className="primary-button" type="submit" disabled={busy}>{busy ? "Thinking…" : "Send ↑"}</button></div></form></div></div>;
}

function Models({ token, workspaceId }: { token: string; workspaceId: string }) {
  const [providers, setProviders] = useState<Provider[]>([]);
  const [error, setError] = useState("");
  const load = () => api<Provider[]>(`/workspaces/${workspaceId}/providers`, {}, token).then(setProviders).catch((e: Error) => setError(e.message));
  useEffect(() => { if (workspaceId) load(); }, [workspaceId]);
  return <><PageHeader title="Models & APIs" description="Configure local and hosted model providers. Keys are encrypted by the backend." />{error && <p className="error">{error}</p>}<div className="provider-grid">{providers.map((provider) => <ProviderCard key={provider.provider} provider={provider} token={token} workspaceId={workspaceId} refresh={load} />)}</div></>;
}

function ProviderCard({ provider, token, workspaceId, refresh }: { provider: Provider; token: string; workspaceId: string; refresh: () => void }) {
  const [apiKey, setApiKey] = useState("");
  const [model, setModel] = useState(provider.model);
  const [baseUrl, setBaseUrl] = useState(provider.base_url);
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);
  async function save() {
    setBusy(true); setStatus("");
    try {
      await api(`/workspaces/${workspaceId}/providers/${provider.provider}`, { method: "PUT", body: JSON.stringify({ api_key: apiKey || undefined, model, base_url: baseUrl, enabled: true }) }, token);
      setApiKey(""); setStatus("Saved securely."); refresh();
    } catch (error) { setStatus(error instanceof Error ? error.message : "Save failed"); } finally { setBusy(false); }
  }
  async function test() {
    setBusy(true); setStatus("Testing connection…");
    try {
      const result = await api<{ ok: boolean; message: string }>(`/workspaces/${workspaceId}/providers/${provider.provider}/test`, { method: "POST" }, token);
      setStatus(result.message);
    } catch (error) { setStatus(error instanceof Error ? error.message : "Test failed"); } finally { setBusy(false); }
  }
  return <div className="panel provider-card"><div className="panel-heading"><div><h3>{provider.provider === "google" ? "Google AI Studio" : provider.provider === "huggingface" ? "Hugging Face Hub" : provider.provider[0].toUpperCase() + provider.provider.slice(1)}</h3><span className={`status ${provider.configured ? "" : "not-configured"}`}>{provider.configured ? "Configured" : "Not configured"}</span></div><span className="feature-icon">◎</span></div><label>Model<select value={model} onChange={(event) => setModel(event.target.value)}>{provider.models.map((item) => <option value={item} key={item}>{item}</option>)}</select></label><label>Base URL<input value={baseUrl} onChange={(event) => setBaseUrl(event.target.value)} /></label>{provider.requires_api_key && <label>API key<input value={apiKey} onChange={(event) => setApiKey(event.target.value)} type="password" placeholder={provider.configured ? "Saved — enter a replacement" : "Paste your API key"} /></label>}<div className="provider-actions"><button className="secondary-button" onClick={test} disabled={busy}>Test connection</button><button className="primary-button" onClick={save} disabled={busy}>Save</button></div>{status && <small className={status.includes("failed") || status.includes("requires") ? "error" : "success"}>{status}</small>}</div>;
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
