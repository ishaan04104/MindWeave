"use client";

import { useState } from "react";
import { api, Dataset } from "../lib/api";

export function SourceUpload({ token, workspaceId, refresh }: {
  token: string; workspaceId: string; refresh: () => Promise<void>;
}) {
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState("");
  return <div className="panel"><label>Upload CSV, XLSX, PDF, DOCX, SQLite (.sqlite/.db), or TXT/MD
    <input type="file" accept=".csv,.xlsx,.pdf,.docx,.sqlite,.db,.txt,.md" multiple disabled={busy} onChange={async event => {
      const files = Array.from(event.target.files ?? []);
      event.target.value = "";
      setBusy(true);
      try {
        for (const file of files) {
          setStatus(`Uploading ${file.name}…`);
          const root = `/workspaces/${workspaceId}/datasets`;
          const dataset = await api<Dataset>(root, {
            method: "POST", body: JSON.stringify({ name: `${file.name.slice(0, 90)} ${Date.now()}` }),
          }, token);
          const form = new FormData(); form.append("file", file);
          await api(`${root}/${dataset.id}/versions`, { method: "POST", body: form }, token);
        }
        setStatus(`${files.length} files uploaded.`);
      } catch (e) { setStatus(e instanceof Error ? e.message : "Upload failed"); }
      finally { setBusy(false); await refresh(); }
    }} />
  </label><p role="status">{status}</p></div>;
}

export function SourceInspect({ token, workspaceId, dataset }: {
  token: string; workspaceId: string; dataset: Dataset;
}) {
  const [detail, setDetail] = useState<unknown>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  return <div><button className="secondary-button" disabled={busy} onClick={async () => {
    if (detail) { setDetail(null); return; }
    setBusy(true); setError("");
    try {
      setDetail(await api(`/workspaces/${workspaceId}/datasets/${dataset.id}/versions/${dataset.version}`, {}, token));
    } catch (e) { setError(e instanceof Error ? e.message : "Inspection failed"); }
    finally { setBusy(false); }
  }}>{detail ? "Close" : "Inspect"}</button>
    {error && <p className="error">{error}</p>}
    {!!detail && <pre style={{ maxWidth: "70vw", maxHeight: 450, overflow: "auto" }}>{JSON.stringify(detail, null, 2)}</pre>}
  </div>;
}
