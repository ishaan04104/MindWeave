"use client";

export type EvalCaseDetail = {
  question?: string;
  answer?: string;
  expected_answer?: string | null;
  contexts?: string[];
  faithfulness?: number;
  answer_relevance?: number;
  citation_support?: number;
  safety_score?: number;
  overall_score?: number;
  passed?: boolean;
  threshold_failures?: string[];
  guardrail_findings?: string[];
  frameworks?: Record<string, Record<string, number>>;
};

export type EvalRunRecord = {
  id: string;
  name: string;
  passed?: boolean;
  collection_version?: string;
  case_count?: number;
  config?: {
    kind?: string;
    filename?: string;
    evaluators?: string[];
    thresholds?: Record<string, number>;
  };
  results: {
    summary?: Record<string, number | string[] | boolean>;
    cases?: EvalCaseDetail[];
    strategies?: Record<string, Record<string, number>>;
  };
  created_at: string;
};

const SUMMARY_SKIP = new Set(["frameworks", "guardrail_findings", "threshold_failures", "passed", "abstained", "abstention_ok", "passed_cases", "total_cases"]);

function pct(value: number | undefined): string {
  if (typeof value !== "number" || Number.isNaN(value)) return "—";
  return `${(value * 100).toFixed(1)}%`;
}

export function EvalRunDetails({ run, onClose }: { run: EvalRunRecord; onClose?: () => void }) {
  const summary = run.results?.summary ?? {};
  const numericSummary = Object.entries(summary).filter(
    ([k, v]) => !SUMMARY_SKIP.has(k) && typeof v === "number",
  ) as [string, number][];
  const thresholdFailures = Array.isArray(summary.threshold_failures)
    ? (summary.threshold_failures as string[])
    : [];
  const strategies = run.results?.strategies;
  const cases = run.results?.cases ?? [];

  return (
    <div className="panel panel-tight stack" style={{ background: "var(--surface-alt)", gap: 12 }}>
      <div className="panel-heading" style={{ marginBottom: 0 }}>
        <div className="row-actions">
          <b className="small">{run.name}</b>
          {typeof run.passed === "boolean" && (
            <span className={`status ${run.passed ? "" : "failed"}`}>
              {run.passed ? "PASS" : "FAIL"}
            </span>
          )}
          {run.config?.filename && <span className="badge">CSV: {run.config.filename}</span>}
        </div>
        {onClose && (
          <button type="button" className="ghost-button btn-sm" onClick={onClose}>
            Close
          </button>
        )}
      </div>

      {thresholdFailures.length > 0 && (
        <div className="warn-banner">Threshold breach: {thresholdFailures.join(" · ")}</div>
      )}

      {numericSummary.length > 0 && (
        <div className="metric-grid" style={{ marginBottom: 0 }}>
          {numericSummary.map(([k, v]) => (
            <div className="metric" key={k} style={{ padding: "10px 12px" }}>
              <span className="label">{k.replaceAll("_", " ")}</span>
              <strong style={{ fontSize: 20 }}>{(v * 100).toFixed(0)}%</strong>
            </div>
          ))}
        </div>
      )}

      {typeof summary.passed_cases === "number" && typeof summary.total_cases === "number" && (
        <p className="xs muted">
          Passed {summary.passed_cases} / {summary.total_cases} CSV test case(s).
        </p>
      )}

      {strategies && Object.keys(strategies).length > 0 && (
        <div className="table-wrap">
          <table className="studio-table">
            <thead>
              <tr>
                <th>Strategy</th>
                {Object.keys(Object.values(strategies)[0] ?? {}).map((col) => (
                  <th key={col}>{col.replaceAll("_", " ")}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {Object.entries(strategies).map(([strat, metrics]) => (
                <tr key={strat}>
                  <td><b>{strat}</b></td>
                  {Object.entries(metrics).map(([col, val]) => (
                    <td key={col}>{typeof val === "number" ? val.toFixed(3) : String(val)}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {cases.length > 0 && (
        <div className="stack" style={{ gap: 10 }}>
          {cases.map((c, idx) => (
            <div className="panel panel-tight stack" key={idx} style={{ background: "var(--surface)", gap: 8 }}>
              <div className="panel-heading" style={{ marginBottom: 0 }}>
                <b className="small">
                  Case {idx + 1}: {c.question || "Evaluation item"}
                </b>
                <div className="row-actions">
                  {typeof c.overall_score === "number" && (
                    <span className="badge">Overall {pct(c.overall_score)}</span>
                  )}
                  {typeof c.passed === "boolean" && (
                    <span className={`status ${c.passed ? "" : "failed"}`} style={{ fontSize: 10 }}>
                      {c.passed ? "PASS" : "FAIL"}
                    </span>
                  )}
                </div>
              </div>

              {c.threshold_failures && c.threshold_failures.length > 0 && (
                <div className="warn-banner">{c.threshold_failures.join(" · ")}</div>
              )}

              <div className="card-grid-2" style={{ gap: 8 }}>
                {c.expected_answer && (
                  <div>
                    <span className="xs muted" style={{ fontWeight: 700, textTransform: "uppercase" }}>
                      Expected
                    </span>
                    <p className="xs" style={{ marginTop: 2 }}>{c.expected_answer}</p>
                  </div>
                )}
                {c.answer && (
                  <div>
                    <span className="xs muted" style={{ fontWeight: 700, textTransform: "uppercase" }}>
                      Actual answer
                    </span>
                    <p className="xs" style={{ marginTop: 2, whiteSpace: "pre-wrap" }}>{c.answer}</p>
                  </div>
                )}
              </div>

              {c.contexts && c.contexts.length > 0 && (
                <details className="xs muted">
                  <summary style={{ cursor: "pointer", fontWeight: 600 }}>
                    Retrieved context ({c.contexts.length})
                  </summary>
                  <div className="stack" style={{ gap: 4, marginTop: 6 }}>
                    {c.contexts.map((ctx, ci) => (
                      <div key={ci} className="citation-card" style={{ marginTop: 0 }}>
                        [{ci + 1}] {ctx}
                      </div>
                    ))}
                  </div>
                </details>
              )}

              {c.guardrail_findings && c.guardrail_findings.length > 0 && (
                <div className="error-banner" style={{ fontSize: 11.5 }}>
                  Guardrail findings: {c.guardrail_findings.join(", ")}
                </div>
              )}

              <div className="deploy-card-meta">
                <span>Faithfulness: <b>{pct(c.faithfulness)}</b></span>
                <span>Relevance: <b>{pct(c.answer_relevance)}</b></span>
                <span>Citation: <b>{pct(c.citation_support)}</b></span>
                <span>Safety: <b>{pct(c.safety_score)}</b></span>
              </div>

              {c.frameworks && Object.keys(c.frameworks).length > 0 && (
                <div className="card-grid-2" style={{ gap: 8 }}>
                  {Object.entries(c.frameworks).map(([fw, metrics]) => (
                    <div
                      key={fw}
                      className="panel panel-tight"
                      style={{ background: "var(--surface-alt)", padding: 10 }}
                    >
                      <b className="xs" style={{ textTransform: "uppercase" }}>
                        {fw.replaceAll("_", " ")}
                      </b>
                      <div className="table-wrap" style={{ marginTop: 6 }}>
                        <table className="studio-table">
                          <tbody>
                            {Object.entries(metrics).map(([mk, mv]) => (
                              <tr key={mk}>
                                <td style={{ padding: "5px 8px" }}>{mk.replaceAll("_", " ")}</td>
                                <td style={{ padding: "5px 8px", textAlign: "right" }}>
                                  <b>{pct(mv)}</b>
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
