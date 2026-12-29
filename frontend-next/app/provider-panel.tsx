"use client";

import { useEffect, useState } from "react";
import { api } from "../lib/api";

type Provider = {
  provider: string; configured: boolean; model: string;
  base_url: string; requires_api_key: boolean; models: string[];
};

export function ProviderPanel({ token, workspaceId }: { token: string; workspaceId: string }) {
  const [providers, setProviders] = useState<Provider[]>([]);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    if (!workspaceId) return;
    let active = true;
    setError(""); setLoading(true); setProviders([]);
    api<Provider[]>(`/workspaces/${workspaceId}/providers`, {}, token)
      .then(items => { if (active) setProviders(items); })
      .catch(e => { if (active) setError(e.message); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [token, workspaceId, retry]);
  return <><h1>Models & APIs</h1>
    <p>Enter your API key in the provider card below, then choose Save &amp; refresh models. Ollama does not need a key.</p>
    {(loading || !workspaceId) && <p role="status">Loading provider settings…</p>}
    <div className="panel"><h3>Retrieval and embeddings</h3>
      <p>Retrieval currently uses local lexical and character-based search, with no neural embedding model or embedding API calls.</p>
    </div>
    {error && <div role="alert"><p className="error">Could not load provider settings: {error}</p><button onClick={() => setRetry(value => value + 1)}>Retry</button></div>}
    <div className="provider-grid">{providers.map(item => <Card key={`${workspaceId}-${item.provider}`} config={item} token={token} workspaceId={workspaceId} />)}</div>
  </>;
}

function Card({ config, token, workspaceId }: { config: Provider; token: string; workspaceId: string }) {
  const root = `/workspaces/${workspaceId}/providers/${config.provider}`;
  const [model, setModel] = useState(config.model);
  const [url, setUrl] = useState(config.base_url);
  const [key, setKey] = useState("");
  const [models, setModels] = useState(config.models);
  const [live, setLive] = useState(false);
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState("");
  const [failed, setFailed] = useState(false);
  async function action(kind: "save" | "models" | "test") {
    setBusy(true); setStatus("Working…"); setFailed(false);
    try {
      await api(root, { method: "PUT", body: JSON.stringify({
        model, base_url: url, api_key: key || undefined, enabled: true,
      }) }, token);
      setKey("");
      if (kind === "models") {
        const items = await api<string[]>(`${root}/models`, {}, token);
        setModels(items); setLive(true);
        setStatus(`${items.length} models discovered. Select one and save.`);
      } else if (kind === "test") {
        const result = await api<{ ok: boolean; message: string }>(`${root}/test`, { method: "POST" }, token);
        setFailed(!result.ok); setStatus(result.message);
      } else setStatus("Saved securely.");
    } catch (e) { setFailed(true); setStatus(e instanceof Error ? e.message : "Request failed"); }
    finally { setBusy(false); }
  }
  return <section className="panel provider-card">
    <h3>{config.provider === "google" ? "Google AI Studio" : config.provider === "huggingface" ? "Hugging Face Inference Providers" : config.provider}</h3>
    {config.requires_api_key && <label>API key / access token<input type="password" autoComplete="off" value={key} onChange={e => setKey(e.target.value)} placeholder={config.configured ? "Leave blank to keep saved key" : "Paste your provider API key here"} /></label>}
    <label>Model<input list={`models-${config.provider}`} value={model} onChange={e => setModel(e.target.value)} />
      <datalist id={`models-${config.provider}`}>{models.map(item => <option key={item} value={item} />)}</datalist>
    </label>
    <label>{live ? (config.provider === "ollama" ? "Installed models" : "Live catalog") : "Suggested models (availability unverified)"}
      <select value={models.includes(model) ? model : ""} onChange={e => setModel(e.target.value)}>
        <option value="" disabled>Select a model</option>
        {models.map(item => <option key={item}>{item}</option>)}
      </select>
    </label>
    <p className="small muted">You can also enter any supported model ID. Access, pricing, and quotas depend on the provider account.</p>
    <label>Base URL<input value={url} onChange={e => setUrl(e.target.value)} /></label>
    {config.provider === "ollama" && <p>Start <code>ollama serve</code> on the backend machine. Install a model with <code>ollama pull {model}</code>, then refresh models.</p>}
    <div className="provider-actions">
      <button disabled={busy} onClick={() => action("models")}>Save & refresh models</button>
      <button disabled={busy} onClick={() => action("test")}>Save & test generation</button>
      <button disabled={busy} onClick={() => action("save")}>Save</button>
    </div>
    {status && <p role="status" className={failed ? "error" : "success"}>{status}</p>}
  </section>;
}
