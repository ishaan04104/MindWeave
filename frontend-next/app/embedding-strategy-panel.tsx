"use client";

import { useEffect, useState } from "react";
import { api } from "../lib/api";

type RagConfig = {
  embedding_provider: string;
  embedding_model: string;
  chunking_strategy: "fixed" | "section" | "page" | "delimiter";
  chunk_size: number;
  chunk_overlap: number;
  delimiter: string;
  section_pattern: string | null;
  retrieval_strategy: string;
  top_k: number;
  per_index_k: number;
  min_confidence: number;
  rrf_k: number;
  semantic_weight: number;
  lexical_weight: number;
  rerank_enabled: boolean;
  local_only: boolean;
};

type EmbeddingProviderInfo = {
  provider: string;
  default_model: string;
  default_url: string;
  local: boolean;
  requires_api_key: boolean;
  configured: boolean;
  models: string[];
  description: string;
};

type RagIndex = {
  id: string;
  status: string;
  embedding_provider: string;
  embedding_model: string;
  embedding_dim: number;
  chunking_strategy: string;
  chunk_count: number;
  dataset_count: number;
  duration_ms: number;
  error: string | null;
  created_at: string;
};

type ChunkPreview = {
  chunk_id: string;
  dataset_name: string;
  table_name: string;
  row_number: number;
  heading: string | null;
  locator: Record<string, string | number>;
  char_count: number;
  token_count: number;
  excerpt: string;
};

type SearchCitation = {
  citation_id: string;
  rank: number;
  score: number;
  confidence: number;
  lexical_score: number | null;
  semantic_score: number | null;
  lexical_rank: number | null;
  semantic_rank: number | null;
  dataset_name: string;
  table_name: string;
  source_version: number;
  heading: string | null;
  locator: Record<string, string | number>;
  excerpt: string;
};

type SearchResponse = {
  strategy: string;
  used_vector_index: boolean;
  embedding_provider: string;
  embedding_model: string;
  chunking_strategy: string;
  total_chunks: number;
  filtered_out_count: number;
  duration_ms: number;
  citations: SearchCitation[];
};

const DEFAULT_CONFIG: RagConfig = {
  embedding_provider: "local_tfidf",
  embedding_model: "tfidf-hash-v1",
  chunking_strategy: "section",
  chunk_size: 1200,
  chunk_overlap: 160,
  delimiter: "\n\n",
  section_pattern: null,
  retrieval_strategy: "hybrid",
  top_k: 5,
  per_index_k: 30,
  min_confidence: 0,
  rrf_k: 60,
  semantic_weight: 0.5,
  lexical_weight: 0.5,
  rerank_enabled: false,
  local_only: true,
};

export function EmbeddingStrategyPanel({
  token,
  workspaceId,
}: {
  token: string;
  workspaceId: string;
}) {
  const root = `/workspaces/${workspaceId}/retrieval`;
  const [config, setConfig] = useState<RagConfig>(DEFAULT_CONFIG);
  const [providers, setProviders] = useState<EmbeddingProviderInfo[]>([]);
  const [modelOptions, setModelOptions] = useState<string[]>([]);
  const [indexes, setIndexes] = useState<RagIndex[]>([]);
  const [previews, setPreviews] = useState<ChunkPreview[]>([]);
  const [previewTotal, setPreviewTotal] = useState(0);
  const [query, setQuery] = useState("");
  const [searchResult, setSearchResult] = useState<SearchResponse | null>(null);
  const [benchmarks, setBenchmarks] = useState<
    { id: string; name: string; top_k: number; case_count: number; results: { strategies: Record<string, Record<string, number>> }; created_at: string }[]
  >([]);
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");

  async function loadAll() {
    const [cfg, cat, idx, evals] = await Promise.all([
      api<RagConfig>(`${root}/config`, {}, token),
      api<EmbeddingProviderInfo[]>(`${root}/embedding-providers`, {}, token),
      api<RagIndex[]>(`${root}/indexes`, {}, token),
      api<
        { id: string; name: string; top_k: number; case_count: number; results: { strategies: Record<string, Record<string, number>> }; created_at: string }[]
      >(`${root}/benchmarks`, {}, token),
    ]);
    setConfig(cfg);
    setProviders(cat);
    setIndexes(idx);
    setBenchmarks(evals);
    const active = cat.find((item) => item.provider === cfg.embedding_provider);
    setModelOptions(active?.models ?? [cfg.embedding_model]);
  }

  useEffect(() => {
    if (!workspaceId) return;
    loadAll().catch((e: Error) => setError(e.message));
  }, [workspaceId, token]);

  async function saveConfig() {
    setBusy(true);
    setError("");
    setStatus("Saving RAG strategy…");
    try {
      const updated = await api<RagConfig>(
        `${root}/config`,
        { method: "PUT", body: JSON.stringify(config) },
        token,
      );
      setConfig(updated);
      setStatus("Strategy saved.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to save strategy");
      setStatus("");
    } finally {
      setBusy(false);
    }
  }

  async function refreshModels() {
    setBusy(true);
    setError("");
    try {
      const list = await api<string[]>(
        `${root}/embedding-providers/${config.embedding_provider}/models`,
        {},
        token,
      );
      setModelOptions(list);
      setStatus(`Discovered ${list.length} embedding model(s).`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not discover embedding models");
    } finally {
      setBusy(false);
    }
  }

  async function previewChunks() {
    setBusy(true);
    setError("");
    try {
      const res = await api<{ total_chunks: number; chunks: ChunkPreview[] }>(
        `${root}/chunks/preview`,
        {
          method: "POST",
          body: JSON.stringify({
            chunking_strategy: config.chunking_strategy,
            chunk_size: config.chunk_size,
            chunk_overlap: config.chunk_overlap,
            delimiter: config.delimiter || "\\n\\n",
            section_pattern: config.section_pattern || null,
            limit: 12,
          }),
        },
        token,
      );
      setPreviewTotal(res.total_chunks);
      setPreviews(res.chunks);
      setStatus(`Previewed ${res.chunks.length} of ${res.total_chunks} chunk(s).`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Preview failed");
    } finally {
      setBusy(false);
    }
  }

  async function buildIndex() {
    setBusy(true);
    setError("");
    setStatus("Building vector index…");
    try {
      await api<RagConfig>(
        `${root}/config`,
        { method: "PUT", body: JSON.stringify(config) },
        token,
      );
      const built = await api<RagIndex>(
        `${root}/index`,
        {
          method: "POST",
          body: JSON.stringify({
            embedding_provider: config.embedding_provider,
            embedding_model: config.embedding_model,
            chunking_strategy: config.chunking_strategy,
            chunk_size: config.chunk_size,
            chunk_overlap: config.chunk_overlap,
            delimiter: config.delimiter || "\\n\\n",
            section_pattern: config.section_pattern || null,
            local_only: config.local_only,
          }),
        },
        token,
      );
      setStatus(
        `Index ready: ${built.chunk_count} chunks · ${built.embedding_dim}-dim · ${built.duration_ms} ms`,
      );
      setIndexes(await api<RagIndex[]>(`${root}/indexes`, {}, token));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Index build failed");
      setStatus("");
    } finally {
      setBusy(false);
    }
  }

  async function runSearch() {
    if (!query.trim()) return;
    setBusy(true);
    setError("");
    try {
      const res = await api<SearchResponse>(
        `${root}/search`,
        {
          method: "POST",
          body: JSON.stringify({
            query: query.trim(),
            strategy: config.retrieval_strategy,
            top_k: config.top_k,
            min_confidence: config.min_confidence,
            rrf_k: config.rrf_k,
            per_index_k: config.per_index_k,
            semantic_weight: config.semantic_weight,
            lexical_weight: config.lexical_weight,
            rerank_enabled: config.rerank_enabled,
          }),
        },
        token,
      );
      setSearchResult(res);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Search failed");
    } finally {
      setBusy(false);
    }
  }

  const selectedProvider = providers.find((p) => p.provider === config.embedding_provider);

  return (
    <div className="stack" style={{ gap: 20 }}>
      <div className="page-header" style={{ marginBottom: 8 }}>
        <div>
          <p className="eyebrow">RAG CONFIGURATION</p>
          <h1>Embedding &amp; RAG Strategy</h1>
          <p className="muted">
            Control embedding models, chunking (section, page, delimiter, fixed),
            Top-K, confidence threshold, and semantic / lexical / hybrid RRF fusion.
          </p>
        </div>
        <div className="provider-actions">
          <button className="secondary-button" disabled={busy} onClick={saveConfig}>
            Save strategy
          </button>
          <button className="primary-button" disabled={busy} onClick={buildIndex}>
            Build vector index
          </button>
        </div>
      </div>

      {status && <p className="success" role="status">{status}</p>}
      {error && <p className="error" role="alert">{error}</p>}

      <div className="provider-grid">
        <section className="panel provider-card">
          <h3>Embedding model</h3>
          <label>
            Provider
            <select
              value={config.embedding_provider}
              onChange={(e) => {
                const next = e.target.value;
                const info = providers.find((item) => item.provider === next);
                setConfig((cur) => ({
                  ...cur,
                  embedding_provider: next,
                  embedding_model: info?.default_model ?? cur.embedding_model,
                  local_only: info?.local ? cur.local_only : false,
                }));
                setModelOptions(info?.models ?? []);
              }}
            >
              {providers.map((item) => (
                <option key={item.provider} value={item.provider}>
                  {item.provider} {item.local ? "(local)" : "(remote)"}
                  {item.requires_api_key && !item.configured ? " — key missing" : ""}
                </option>
              ))}
            </select>
          </label>
          {selectedProvider && (
            <p className="small muted">{selectedProvider.description}</p>
          )}
          <label>
            Model ID
            <input
              list="embedding-model-list"
              value={config.embedding_model}
              onChange={(e) => setConfig({ ...config, embedding_model: e.target.value })}
            />
            <datalist id="embedding-model-list">
              {modelOptions.map((m) => (
                <option key={m} value={m} />
              ))}
            </datalist>
          </label>
          <label style={{ display: "flex", gap: 8, alignItems: "center" }}>
            <input
              type="checkbox"
              style={{ width: "auto" }}
              checked={config.local_only}
              onChange={(e) => setConfig({ ...config, local_only: e.target.checked })}
            />
            Enforce local-only embeddings
          </label>
          <button className="secondary-button" disabled={busy} onClick={refreshModels}>
            Discover embedding models
          </button>
        </section>

        <section className="panel provider-card">
          <h3>Chunking strategy</h3>
          <label>
            Chunking type
            <select
              value={config.chunking_strategy}
              onChange={(e) =>
                setConfig({
                  ...config,
                  chunking_strategy: e.target.value as RagConfig["chunking_strategy"],
                })
              }
            >
              <option value="section">Section (headings &amp; policy titles)</option>
              <option value="page">Page (keep full PDF page / record)</option>
              <option value="delimiter">Delimiter (custom separator)</option>
              <option value="fixed">Fixed window (sliding character window)</option>
            </select>
          </label>
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12 }}>
            <label>
              Chunk size (chars)
              <input
                type="number"
                min={64}
                max={8192}
                value={config.chunk_size}
                onChange={(e) => setConfig({ ...config, chunk_size: Number(e.target.value) })}
              />
            </label>
            <label>
              Overlap (chars)
              <input
                type="number"
                min={0}
                max={2048}
                value={config.chunk_overlap}
                onChange={(e) => setConfig({ ...config, chunk_overlap: Number(e.target.value) })}
              />
            </label>
          </div>
          {config.chunking_strategy === "delimiter" && (
            <label>
              Delimiter (supports \n\n, \t, ---)
              <input
                value={config.delimiter}
                onChange={(e) => setConfig({ ...config, delimiter: e.target.value })}
              />
            </label>
          )}
          {config.chunking_strategy === "section" && (
            <label>
              Custom heading regex (optional)
              <input
                placeholder="e.g. ^#{1,3}\s+.+"
                value={config.section_pattern ?? ""}
                onChange={(e) =>
                  setConfig({ ...config, section_pattern: e.target.value || null })
                }
              />
            </label>
          )}
          <button className="secondary-button" disabled={busy} onClick={previewChunks}>
            Preview chunks
          </button>
        </section>
      </div>

      <section className="panel stack" style={{ gap: 14 }}>
        <h3>Retrieval &amp; Hybrid RRF controls</h3>
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(180px, 1fr))", gap: 14 }}>
          <label>
            RAG mode
            <select
              value={config.retrieval_strategy}
              onChange={(e) => setConfig({ ...config, retrieval_strategy: e.target.value })}
            >
              <option value="hybrid">Hybrid (BM25 + Semantic + RRF)</option>
              <option value="semantic">Semantic (Dense Vector Cosine)</option>
              <option value="bm25">Lexical (BM25)</option>
              <option value="tfidf">Lexical (TF-IDF Char N-gram)</option>
              <option value="exact_field">Exact Field / Error Code</option>
              <option value="rerank">Hybrid RRF + Rerank</option>
              <option value="auto">Auto (Advisor)</option>
            </select>
          </label>
          <label>
            Top K ({config.top_k})
            <input
              type="range"
              min={1}
              max={20}
              value={config.top_k}
              onChange={(e) => setConfig({ ...config, top_k: Number(e.target.value) })}
            />
          </label>
          <label>
            Min confidence ({config.min_confidence.toFixed(2)})
            <input
              type="range"
              min={0}
              max={1}
              step={0.05}
              value={config.min_confidence}
              onChange={(e) => setConfig({ ...config, min_confidence: Number(e.target.value) })}
            />
          </label>
          <label>
            RRF constant k
            <input
              type="number"
              min={1}
              max={500}
              value={config.rrf_k}
              onChange={(e) => setConfig({ ...config, rrf_k: Number(e.target.value) })}
            />
          </label>
        </div>
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(180px, 1fr))", gap: 14 }}>
          <label>
            Semantic weight ({config.semantic_weight.toFixed(2)})
            <input
              type="range"
              min={0}
              max={2}
              step={0.1}
              value={config.semantic_weight}
              onChange={(e) => setConfig({ ...config, semantic_weight: Number(e.target.value) })}
            />
          </label>
          <label>
            Lexical weight ({config.lexical_weight.toFixed(2)})
            <input
              type="range"
              min={0}
              max={2}
              step={0.1}
              value={config.lexical_weight}
              onChange={(e) => setConfig({ ...config, lexical_weight: Number(e.target.value) })}
            />
          </label>
          <label>
            Per-index candidate K
            <input
              type="number"
              min={5}
              max={200}
              value={config.per_index_k}
              onChange={(e) => setConfig({ ...config, per_index_k: Number(e.target.value) })}
            />
          </label>
          <label style={{ display: "flex", gap: 8, alignItems: "center", alignSelf: "end" }}>
            <input
              type="checkbox"
              style={{ width: "auto" }}
              checked={config.rerank_enabled}
              onChange={(e) => setConfig({ ...config, rerank_enabled: e.target.checked })}
            />
            Apply exact/coverage rerank
          </label>
        </div>
      </section>

      <section className="panel stack" style={{ gap: 12 }}>
        <h3>Test RAG retrieval</h3>
        <div style={{ display: "flex", gap: 10 }}>
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Try a query (e.g. refund policy, E402, authentication)…"
          />
          <button className="primary-button" disabled={busy || !query.trim()} onClick={runSearch}>
            Search
          </button>
        </div>
        {searchResult && (
          <div className="stack" style={{ gap: 10 }}>
            <p className="small muted">
              Strategy: <b>{searchResult.strategy}</b> · Vector index:{" "}
              <b>{searchResult.used_vector_index ? "Yes" : "Live fallback"}</b> ·{" "}
              {searchResult.embedding_provider}/{searchResult.embedding_model} ·{" "}
              {searchResult.total_chunks} chunks · Filtered out:{" "}
              {searchResult.filtered_out_count} · {searchResult.duration_ms} ms
            </p>
            {searchResult.citations.map((item) => (
              <div className="panel" key={item.citation_id} style={{ padding: 14 }}>
                <div className="panel-heading" style={{ marginBottom: 6 }}>
                  <b>
                    #{item.rank} {item.dataset_name}/{item.table_name}
                    {item.heading ? ` · ${item.heading}` : ""}
                  </b>
                  <span className="badge">
                    conf {(item.confidence * 100).toFixed(0)}% · score {item.score.toFixed(4)}
                  </span>
                </div>
                <p className="small muted" style={{ margin: "0 0 6px" }}>
                  locator {JSON.stringify(item.locator)}
                  {item.lexical_rank ? ` · lex #${item.lexical_rank} (${item.lexical_score?.toFixed(3)})` : ""}
                  {item.semantic_rank ? ` · sem #${item.semantic_rank} (${item.semantic_score?.toFixed(3)})` : ""}
                </p>
                <p style={{ margin: 0 }}>{item.excerpt}</p>
              </div>
            ))}
          </div>
        )}
      </section>

      {previews.length > 0 && (
        <section className="panel stack" style={{ gap: 10 }}>
          <h3>Chunk preview ({previews.length} of {previewTotal})</h3>
          {previews.map((chunk) => (
            <div key={chunk.chunk_id} style={{ borderTop: "1px solid var(--line)", paddingTop: 10 }}>
              <p className="small muted" style={{ margin: 0 }}>
                <b>{chunk.dataset_name}/{chunk.table_name}</b> · {JSON.stringify(chunk.locator)}
                {chunk.heading ? ` · Heading: ${chunk.heading}` : ""} · ~{chunk.token_count} tokens
              </p>
              <p style={{ margin: "4px 0 0", whiteSpace: "pre-wrap" }}>{chunk.excerpt}</p>
            </div>
          ))}
        </section>
      )}

      <section className="panel">
        <h3>Index history</h3>
        {indexes.length ? (
          indexes.map((idx) => (
            <div className="source-row" key={idx.id}>
              <div>
                <b>
                  {idx.embedding_provider}/{idx.embedding_model} ({idx.chunking_strategy})
                </b>
                <small>
                  {idx.chunk_count} chunks · {idx.embedding_dim}-dim · {idx.dataset_count} dataset(s) · {idx.duration_ms} ms
                </small>
              </div>
              <span className="status">{idx.status}</span>
            </div>
          ))
        ) : (
          <p className="muted">No persisted vector index yet. Click Build vector index above.</p>
        )}
      </section>

      <section className="panel stack" style={{ gap: 12 }}>
        <h3>Six-way RAG benchmark history</h3>
        {benchmarks.length ? (
          benchmarks.map((run) => (
            <div key={run.id} style={{ borderTop: "1px solid var(--line)", paddingTop: 10 }}>
              <div className="panel-heading" style={{ marginBottom: 6 }}>
                <b>{run.name}</b>
                <span className="badge">
                  {run.case_count} case(s) · top {run.top_k}
                </span>
              </div>
              <pre style={{ overflow: "auto", maxHeight: 240, margin: 0, fontSize: 12 }}>
                {JSON.stringify(run.results.strategies, null, 2)}
              </pre>
            </div>
          ))
        ) : (
          <p className="muted">
            No benchmark runs yet. Seed the full synthetic demo from Data sources to generate a
            labelled six-way RAG comparison.
          </p>
        )}
      </section>
    </div>
  );
}
