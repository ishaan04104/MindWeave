"use client";

import { useEffect, useRef, useState } from "react";
import { api } from "../lib/api";

export type ProviderSummary = {
  provider: string;
  configured: boolean;
  enabled: boolean;
  model: string;
  base_url: string;
  requires_api_key: boolean;
  models: string[];
};

const PROVIDER_LABELS: Record<string, string> = {
  ollama: "Ollama (Local)",
  groq: "Groq Cloud",
  google: "Google AI Studio",
  huggingface: "Hugging Face",
};

/**
 * Rock-solid provider + model selector used by Chat, Deployments, and Agents.
 * - Never wipes a user's chosen model on unrelated re-renders
 * - Automatically falls back to the first live/installed model when current is missing
 * - Clear native <select> dropdown (no flaky datalist!) + optional Custom ID mode
 * - Shows live readiness pill (Ready / Key Missing / Offline)
 */
export function ModelPicker({
  token,
  workspaceId,
  provider,
  model,
  onChange,
  compact = false,
}: {
  token: string;
  workspaceId: string;
  provider: string;
  model: string;
  onChange: (nextProvider: string, nextModel: string) => void;
  compact?: boolean;
}) {
  const root = `/workspaces/${workspaceId}/providers`;
  const [providers, setProviders] = useState<ProviderSummary[]>([]);
  const [catalog, setCatalog] = useState<Record<string, string[]>>({});
  const [liveState, setLiveState] = useState<Record<string, "idle" | "loading" | "live" | "error">>({});
  const [liveErrors, setLiveErrors] = useState<Record<string, string>>({});
  const [customMode, setCustomMode] = useState(false);
  const fetchedRef = useRef<Set<string>>(new Set());

  useEffect(() => {
    if (!workspaceId) return;
    let active = true;
    api<ProviderSummary[]>(root, {}, token)
      .then((items) => {
        if (!active) return;
        setProviders(items);
        setCatalog((prev) => {
          const next = { ...prev };
          for (const item of items) {
            if (!next[item.provider]) next[item.provider] = item.models;
          }
          return next;
        });
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, [root, token, workspaceId]);

  async function refreshModels(targetProvider: string, force = false) {
    if (!workspaceId) return;
    if (!force && fetchedRef.current.has(targetProvider)) return;
    fetchedRef.current.add(targetProvider);
    setLiveState((s) => ({ ...s, [targetProvider]: "loading" }));
    setLiveErrors((e) => ({ ...e, [targetProvider]: "" }));
    try {
      const items = await api<string[]>(`${root}/${targetProvider}/models`, {}, token);
      if (items.length > 0) {
        setCatalog((c) => ({ ...c, [targetProvider]: items }));
        setLiveState((s) => ({ ...s, [targetProvider]: "live" }));
        // Only auto-correct model if current selection isn't in the live list and not custom mode.
        if (targetProvider === provider && !customMode && !items.includes(model)) {
          onChange(targetProvider, items[0]);
        }
      } else {
        setLiveState((s) => ({ ...s, [targetProvider]: "live" }));
      }
    } catch (err) {
      setLiveState((s) => ({ ...s, [targetProvider]: "error" }));
      setLiveErrors((e) => ({
        ...e,
        [targetProvider]: err instanceof Error ? err.message : "Could not reach provider",
      }));
    }
  }

  useEffect(() => {
    if (providers.length === 0) return;
    const info = providers.find((p) => p.provider === provider);
    if (info && (info.configured || !info.requires_api_key)) {
      refreshModels(provider, false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [provider, providers.length]);

  const currentInfo = providers.find((p) => p.provider === provider);
  const options = Array.from(
    new Set([
      ...(catalog[provider] ?? currentInfo?.models ?? []),
      ...(model ? [model] : []),
    ]),
  ).filter(Boolean);
  const status = liveState[provider] ?? "idle";
  const needsKey = currentInfo?.requires_api_key && !currentInfo.configured;

  function handleProviderChange(nextProvider: string) {
    setCustomMode(false);
    const info = providers.find((p) => p.provider === nextProvider);
    const fallbackList = catalog[nextProvider] ?? info?.models ?? [];
    const nextModel = info?.model || fallbackList[0] || "";
    onChange(nextProvider, nextModel);
  }

  return (
    <div className="stack" style={{ gap: 6 }}>
      <div className="model-picker-bar" style={{ padding: compact ? "8px 10px" : "10px 12px" }}>
        <label>
          Provider
          <select value={provider} onChange={(e) => handleProviderChange(e.target.value)}>
            {(providers.length ? providers.map((p) => p.provider) : ["ollama", "groq", "google", "huggingface"]).map(
              (prov) => {
                const info = providers.find((p) => p.provider === prov);
                const tag = info?.requires_api_key && !info.configured ? " (key missing)" : "";
                return (
                  <option key={prov} value={prov}>
                    {(PROVIDER_LABELS[prov] ?? prov) + tag}
                  </option>
                );
              },
            )}
          </select>
        </label>

        <label style={{ flex: "1.4 1 150px" }}>
          Model {status === "live" ? "· live" : status === "loading" ? "· refreshing…" : ""}
          {customMode ? (
            <input
              placeholder="Enter exact model ID"
              value={model}
              onChange={(e) => onChange(provider, e.target.value)}
            />
          ) : (
            <select
              value={options.includes(model) ? model : options[0] ?? ""}
              onChange={(e) => {
                if (e.target.value === "__custom__") {
                  setCustomMode(true);
                } else {
                  onChange(provider, e.target.value);
                }
              }}
            >
              {options.length === 0 && <option value="">No models discovered</option>}
              {options.map((m) => (
                <option key={m} value={m}>
                  {m}
                </option>
              ))}
              <option value="__custom__">Enter custom model ID…</option>
            </select>
          )}
        </label>

        <div className="row-actions" style={{ paddingBottom: 1 }}>
          {customMode && (
            <button
              type="button"
              className="secondary-button btn-sm"
              onClick={() => setCustomMode(false)}
            >
              List
            </button>
          )}
          <button
            type="button"
            className="secondary-button btn-sm"
            disabled={status === "loading"}
            onClick={() => refreshModels(provider, true)}
            title="Refresh live models from provider"
          >
            ↻ {status === "loading" ? "…" : "Refresh"}
          </button>
        </div>
      </div>

      {needsKey && (
        <div className="warn-banner">
          {PROVIDER_LABELS[provider] ?? provider} needs an API key in <b>Models &amp; APIs</b> before running.
        </div>
      )}
      {status === "error" && liveErrors[provider] && !needsKey && (
        <div className="warn-banner">{liveErrors[provider]}</div>
      )}
    </div>
  );
}
