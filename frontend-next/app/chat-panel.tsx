"use client";

import { FormEvent, useEffect, useState } from "react";
import { api } from "../lib/api";
import { ModelPicker } from "./model-picker";

const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000/api/v1";

type Thread = { id: string; title: string };
type Citation = {
  citation_id: string;
  dataset_name: string;
  table_name?: string;
  heading?: string | null;
  confidence?: number;
  excerpt: string;
};
type Message = { id?: string; role: string; content: string; citations?: Citation[] };
type Detail = {
  messages: Message[];
  results: { kind: string; payload: { message_id?: string; citations?: Citation[] } }[];
};

function restore(detail: Detail): Message[] {
  return detail.messages.map((message) => ({
    ...message,
    citations: detail.results.find(
      (item) => item.kind === "chat" && item.payload.message_id === message.id,
    )?.payload.citations,
  }));
}

export function ChatPanel({ token, workspaceId }: { token: string; workspaceId: string }) {
  const root = `/workspaces/${workspaceId}`;
  const storageKey = `mindweave-thread-${workspaceId}`;
  const modelKey = `mindweave-chat-model-${workspaceId}`;

  const [threads, setThreads] = useState<Thread[]>([]);
  const [thread, setThread] = useState("");
  const [messages, setMessages] = useState<Message[]>([]);
  const [provider, setProvider] = useState("ollama");
  const [model, setModel] = useState("qwen2.5:1.5b");
  const [useRag, setUseRag] = useState(true);
  const [useStream, setUseStream] = useState(true);
  const [ragStrategy, setRagStrategy] = useState("hybrid");
  const [topK, setTopK] = useState(5);
  const [minConf, setMinConf] = useState(0);
  const [prompt, setPrompt] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    const savedModel = window.localStorage.getItem(modelKey);
    if (savedModel) {
      try {
        const parsed = JSON.parse(savedModel) as { provider?: string; model?: string };
        if (parsed.provider) setProvider(parsed.provider);
        if (parsed.model) setModel(parsed.model);
      } catch {}
    }
  }, [modelKey]);

  useEffect(() => {
    if (!workspaceId) return;
    let active = true;
    setError("");
    api<Thread[]>(`${root}/threads`, {}, token)
      .then(async (items) => {
        if (!active) return;
        setThreads(items);
        const saved = window.localStorage.getItem(storageKey);
        if (saved && items.some((item) => item.id === saved)) {
          const detail = await api<Detail>(`${root}/threads/${saved}`, {}, token);
          if (active) {
            setThread(saved);
            setMessages(restore(detail));
          }
        }
      })
      .catch((e: Error) => {
        if (active) setError(e.message);
      });
    return () => {
      active = false;
    };
  }, [root, token, storageKey, workspaceId]);

  function updateModel(nextProvider: string, nextModel: string) {
    setProvider(nextProvider);
    setModel(nextModel);
    window.localStorage.setItem(
      modelKey,
      JSON.stringify({ provider: nextProvider, model: nextModel }),
    );
  }

  async function selectThread(id: string) {
    setBusy(true);
    setError("");
    try {
      const detail = await api<Detail>(`${root}/threads/${id}`, {}, token);
      setThread(id);
      setMessages(restore(detail));
      window.localStorage.setItem(storageKey, id);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Unable to load thread");
    } finally {
      setBusy(false);
    }
  }

  async function send(event?: FormEvent, preset?: string) {
    if (event) event.preventDefault();
    const question = (preset ?? prompt).trim();
    if (busy || !question || !workspaceId || !model.trim()) return;
    setBusy(true);
    setError("");
    try {
      let id = thread;
      if (!id) {
        const created = await api<Thread>(
          `${root}/threads`,
          { method: "POST", body: JSON.stringify({ title: question.slice(0, 180) }) },
          token,
        );
        id = created.id;
        setThread(id);
        window.localStorage.setItem(storageKey, id);
      }
      const bodyPayload = JSON.stringify({
        thread_id: id,
        message: question,
        provider,
        model,
        local_only: provider === "ollama",
        include_context: useRag,
        retrieval_strategy: useRag ? ragStrategy : undefined,
        top_k: useRag ? topK : undefined,
        min_confidence: useRag ? minConf : undefined,
      });

      if (useStream) {
        setMessages((items) => [
          ...items,
          { role: "user", content: question },
          { role: "assistant", content: "", citations: [] },
        ]);
        setPrompt("");
        const response = await fetch(`${API_URL}${root}/chat/stream`, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            Authorization: `Bearer ${token}`,
          },
          body: bodyPayload,
        });
        if (!response.ok || !response.body) {
          const errJson = await response.json().catch(() => null);
          throw new Error(errJson?.detail || `Stream failed (${response.status})`);
        }
        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";
        let eventName = "";
        while (true) {
          const { value, done } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          const lines = buffer.split("\n");
          buffer = lines.pop() ?? "";
          for (const line of lines) {
            if (line.startsWith("event:")) {
              eventName = line.slice(6).trim();
            } else if (line.startsWith("data:")) {
              const raw = line.slice(5).trim();
              if (!raw) continue;
              const data = JSON.parse(raw);
              if (eventName === "meta" && data.citations) {
                setMessages((items) =>
                  items.map((m, i) =>
                    i === items.length - 1 ? { ...m, citations: data.citations } : m,
                  ),
                );
              } else if (eventName === "delta" && typeof data.text === "string") {
                setMessages((items) =>
                  items.map((m, i) =>
                    i === items.length - 1 ? { ...m, content: m.content + data.text } : m,
                  ),
                );
              } else if (eventName === "done" && typeof data.content === "string") {
                setMessages((items) =>
                  items.map((m, i) =>
                    i === items.length - 1 ? { ...m, content: data.content } : m,
                  ),
                );
              } else if (eventName === "error") {
                throw new Error(data.detail || "Streaming error");
              }
            }
          }
        }
      } else {
        const answer = await api<{ content: string; citations: Citation[] }>(
          `${root}/chat`,
          { method: "POST", body: bodyPayload },
          token,
        );
        setMessages((items) => [
          ...items,
          { role: "user", content: question },
          { role: "assistant", content: answer.content, citations: answer.citations },
        ]);
        setPrompt("");
      }
      setThreads(await api<Thread[]>(`${root}/threads`, {}, token));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Chat failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="chat-shell">
      <div className="panel panel-tight stack" style={{ gap: 10 }}>
        <div className="panel-heading" style={{ marginBottom: 0, flexWrap: "wrap" }}>
          <div>
            <h2>Chat Playground</h2>
            <p className="small muted">Direct chat with any configured provider/model and optional workspace RAG grounding.</p>
          </div>
          <div className="row-actions">
            <select
              style={{ width: 220 }}
              value={thread}
              onChange={(e) => selectThread(e.target.value)}
            >
              <option value="">History ({threads.length})…</option>
              {threads.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.title}
                </option>
              ))}
            </select>
            <button
              className="secondary-button btn-sm"
              onClick={() => {
                setThread("");
                setMessages([]);
                setError("");
                window.localStorage.removeItem(storageKey);
              }}
            >
              + New chat
            </button>
          </div>
        </div>

        <ModelPicker
          compact
          token={token}
          workspaceId={workspaceId}
          provider={provider}
          model={model}
          onChange={updateModel}
        />
      </div>

      <div className="chat-window">
        {messages.length === 0 ? (
          <div className="empty-state">
            <div className="blueprint-icon" style={{ background: "var(--primary-soft)", color: "var(--primary)" }}>
              ✦
            </div>
            <h3>Start a conversation</h3>
            <p className="small">Switch models above anytime, or enable Search workspace for grounded RAG citations.</p>
            <div className="row-actions" style={{ justifyContent: "center" }}>
              {[
                "What does our vendor spend policy say?",
                "How do we fix Error E402?",
                "Summarize the key sections in company policies",
              ].map((s) => (
                <button
                  key={s}
                  className="secondary-button btn-sm"
                  onClick={() => send(undefined, s)}
                >
                  {s}
                </button>
              ))}
            </div>
          </div>
        ) : (
          messages.map((item, idx) => (
            <div className={`msg ${item.role}`} key={idx}>
              <div className="msg-avatar">{item.role === "user" ? "U" : "MW"}</div>
              <div style={{ minWidth: 0, flex: 1 }}>
                <div className="msg-bubble" style={{ whiteSpace: "pre-wrap" }}>
                  {item.content}
                </div>
                {item.citations && item.citations.length > 0 && (
                  <div style={{ marginTop: 6 }}>
                    {item.citations.map((c, ci) => (
                      <details className="citation-card" key={c.citation_id}>
                        <summary className="small" style={{ cursor: "pointer", fontWeight: 600 }}>
                          [{ci + 1}] {c.dataset_name}
                          {c.heading ? ` · ${c.heading}` : ""}
                          {typeof c.confidence === "number"
                            ? ` · ${(c.confidence * 100).toFixed(0)}% conf`
                            : ""}
                        </summary>
                        <p className="small muted" style={{ marginTop: 4 }}>
                          {c.excerpt}
                        </p>
                      </details>
                    ))}
                  </div>
                )}
              </div>
            </div>
          ))
        )}
        {busy && <p className="small muted">Generating response…</p>}
      </div>

      {error && <div className="error-banner">{error}</div>}

      <form className="chat-composer" onSubmit={send}>
        <textarea
          rows={2}
          placeholder="Ask anything about your workspace or chat freely…"
          value={prompt}
          onChange={(e) => setPrompt(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              send();
            }
          }}
        />
        <div className="row-actions" style={{ justifyContent: "space-between", flexWrap: "wrap" }}>
          <div className="row-actions">
            <label className="inline-check">
              <input
                type="checkbox"
                checked={useStream}
                onChange={(e) => setUseStream(e.target.checked)}
              />
              Stream (SSE)
            </label>
            <label className="inline-check">
              <input
                type="checkbox"
                checked={useRag}
                onChange={(e) => setUseRag(e.target.checked)}
              />
              Search workspace (RAG)
            </label>
            {useRag && (
              <>
                <select
                  style={{ width: 150, padding: "4px 8px", fontSize: 12 }}
                  value={ragStrategy}
                  onChange={(e) => setRagStrategy(e.target.value)}
                >
                  <option value="hybrid">Hybrid (RRF)</option>
                  <option value="semantic">Semantic</option>
                  <option value="bm25">Lexical (BM25)</option>
                  <option value="tfidf">TF-IDF</option>
                  <option value="exact_field">Exact field</option>
                  <option value="rerank">Hybrid + Rerank</option>
                  <option value="auto">Auto</option>
                </select>
                <span className="xs muted">K:</span>
                <input
                  type="number"
                  min={1}
                  max={20}
                  style={{ width: 58, padding: "4px 6px", fontSize: 12 }}
                  value={topK}
                  onChange={(e) => setTopK(Number(e.target.value))}
                />
                <span className="xs muted">Min:</span>
                <input
                  type="number"
                  min={0}
                  max={1}
                  step={0.05}
                  style={{ width: 64, padding: "4px 6px", fontSize: 12 }}
                  value={minConf}
                  onChange={(e) => setMinConf(Number(e.target.value))}
                />
              </>
            )}
          </div>
          <button
            className="primary-button"
            type="submit"
            disabled={busy || !prompt.trim() || !model.trim()}
          >
            {busy ? "Thinking…" : "Send ↑"}
          </button>
        </div>
      </form>
    </div>
  );
}
