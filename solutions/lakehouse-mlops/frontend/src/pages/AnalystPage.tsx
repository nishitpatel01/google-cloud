import { Database, Play, Sparkles, Table as TableIcon } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { streamAnalysis } from "../api/client";
import { DataChart } from "../components/DataChart";
import { LoopRail } from "../components/LoopRail";
import { SQLInspector } from "../components/SQLInspector";
import type {
  AnalysisResult,
  ExecutionMode,
  LoopStageEvent,
  MetaResponse,
  PackSummary,
  SampleQuestion,
} from "../types/lakehouse";
import { formatDurationMs, formatPercent, formatUsd } from "../utils/format";

interface AnalystPageProps {
  meta: MetaResponse | null;
  pack: PackSummary | null;
  mode: ExecutionMode;
  synthesisModel: string;
  onRunningChange: (running: boolean) => void;
}

interface PackSessionState {
  selectedQuestionId: string;
  customQuestion: string;
  stages: LoopStageEvent[];
  result: AnalysisResult | null;
  error: string;
}

export function AnalystPage({
  meta,
  pack,
  mode,
  synthesisModel,
  onRunningChange,
}: AnalystPageProps) {
  const [sessions, setSessions] = useState<Record<string, PackSessionState>>({});
  const [engineId, setEngineId] = useState<"adk_self_correcting_loop" | "single_shot_sql_baseline">(
    "adk_self_correcting_loop"
  );
  const [judgeModel, setJudgeModel] = useState<string>("vertex-genai-eval");
  const [running, setRunning] = useState<boolean>(false);
  const abortRef = useRef<AbortController | null>(null);

  const judgeOptions = useMemo(() => {
    return (meta?.models ?? []).filter(
      (m) => m.supports_judge && m.model_id !== synthesisModel
    );
  }, [meta, synthesisModel]);

  useEffect(() => {
    if (judgeModel && judgeModel === synthesisModel) {
      setJudgeModel("vertex-genai-eval");
    }
  }, [synthesisModel, judgeModel]);

  const packId = pack?.pack_id ?? "";
  const activeSession: PackSessionState = useMemo(() => {
    if (packId && sessions[packId]) return sessions[packId];
    const firstQ = pack?.questions[0];
    return {
      selectedQuestionId: firstQ?.question_id ?? "custom",
      customQuestion: firstQ?.question ?? "",
      stages: [],
      result: null,
      error: "",
    };
  }, [packId, sessions, pack]);

  const updateSession = (patch: Partial<PackSessionState>) => {
    if (!packId) return;
    setSessions((prev) => {
      const base = prev[packId] ?? activeSession;
      return { ...prev, [packId]: { ...base, ...patch } };
    });
  };

  const handleSelectQuestion = (q: SampleQuestion) => {
    updateSession({
      selectedQuestionId: q.question_id,
      customQuestion: q.question,
      error: "",
    });
  };

  const handleRun = async () => {
    if (!pack || !activeSession.customQuestion.trim()) return;
    abortRef.current?.abort();
    const ctrl = new AbortController();
    abortRef.current = ctrl;

    setRunning(true);
    onRunningChange(true);
    updateSession({ stages: [], result: null, error: "" });

    try {
      await streamAnalysis(
        {
          pack_id: pack.pack_id,
          question_id: activeSession.selectedQuestionId || "custom",
          question: activeSession.customQuestion.trim(),
          engine_id: engineId,
          synthesis_model: synthesisModel,
          judge_model: judgeModel || null,
          mode,
        },
        {
          onStage: (ev) => {
            setSessions((prev) => {
              const cur = prev[pack.pack_id] ?? activeSession;
              return {
                ...prev,
                [pack.pack_id]: { ...cur, stages: [...cur.stages, ev] },
              };
            });
          },
          onResult: (res) => {
            setSessions((prev) => {
              const cur = prev[pack.pack_id] ?? activeSession;
              return { ...prev, [pack.pack_id]: { ...cur, result: res } };
            });
          },
          onError: (msg) => {
            setSessions((prev) => {
              const cur = prev[pack.pack_id] ?? activeSession;
              return { ...prev, [pack.pack_id]: { ...cur, error: msg } };
            });
          },
        },
        ctrl.signal
      );
    } catch (err) {
      if ((err as Error).name !== "AbortError") {
        updateSession({ error: (err as Error).message || "Analysis request failed" });
      }
    } finally {
      setRunning(false);
      onRunningChange(false);
    }
  };

  const res = activeSession.result;
  const totalRecords = Object.values(pack?.record_counts ?? {}).reduce((a, b) => a + b, 0);
  const cols = res && res.rows.length > 0 ? Object.keys(res.rows[0]) : [];

  return (
    <div className="stack-md">
      {pack && (
        <div className="stack-sm">
          <div className="page-header">
            <div>
              <h1 className="page-title">{pack.title}</h1>
              <p className="page-subtitle">
                {pack.tagline} · Lead Persona: <strong>{pack.persona}</strong>
              </p>
            </div>
            <div className="row-wrap">
              <span className="badge badge-verified">{pack.public_data_badge}</span>
              {pack.uses_biglake_parquet && (
                <span className="badge badge-info">BigLake Apache Parquet Enabled</span>
              )}
            </div>
          </div>

          <div className="kpi-grid">
            <div className="kpi-card">
              <div className="kpi-label">Manual Analytics Baseline</div>
              <div className="kpi-value">{formatUsd(pack.manual_baseline_cost_usd)} / deep-dive</div>
              <div className="kpi-sub">~{pack.manual_baseline_hours} hrs typical SQL backlog</div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">Curated Real Public Lakehouse</div>
              <div className="kpi-value">{totalRecords.toLocaleString("en-US")} records</div>
              <div className="kpi-sub">{pack.primary_tables.length} tables · {pack.real_public_share_pct}% public data</div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">SQL Cost &amp; Safety Guard</div>
              <div className="kpi-value">100 MiB Dry-Run Cap</div>
              <div className="kpi-sub">Read-only AST + anti-fan-out critic</div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">Last Query Telemetry</div>
              <div className="kpi-value">
                {res ? `${formatUsd(res.engine_cost_usd)} · ${formatPercent(res.critique?.numeric_groundedness)}` : "Ready"}
              </div>
              <div className="kpi-sub">
                {res
                  ? `${formatDurationMs(res.total_latency_ms)} · ${res.iterations.length} iter(s)`
                  : `Default model: ${synthesisModel}`}
              </div>
            </div>
          </div>
        </div>
      )}

      <div className="workspace-grid">
        <aside className="card stack-sm" aria-label="Curated business questions">
          <div className="card-header">
            <h2 className="card-title">
              <Database size={14} aria-hidden="true" />
              Curated Analytics Queue
            </h2>
            <span className="badge">{pack?.questions.length ?? 0} prompts</span>
          </div>

          {(pack?.questions ?? []).map((q) => {
            const selected = activeSession.selectedQuestionId === q.question_id;
            return (
              <button
                key={q.question_id}
                type="button"
                aria-label={`Select question ${q.question_id}`}
                className={`question-btn ${selected ? "selected" : ""}`}
                onClick={() => handleSelectQuestion(q)}
              >
                <div className="row-wrap">
                  <span className="badge badge-info">{q.question_id}</span>
                  {q.category === "forecast" && <span className="badge badge-modeled">AI.FORECAST</span>}
                  {q.category === "key_drivers" && <span className="badge badge-verified">AI.KEY_DRIVERS</span>}
                  {q.fanout_trap && <span className="badge badge-danger">Fan-Out Trap</span>}
                </div>
                <div className="question-title">{q.title}</div>
                <div className="question-sub">Saves ~{Math.round(q.manual_minutes_saved / 60)}h manual SQL</div>
              </button>
            );
          })}
        </aside>

        <div className="stack-md">
          <section className="card stack-sm" aria-label="Lakehouse query controls">
            <div className="control-bar-flush">
              <div className="control-group control-group-grow">
                <label className="control-label" htmlFor="analyst-question-input">
                  Executive Business Question (Natural Language → Self-Correcting GoogleSQL)
                </label>
                <input
                  id="analyst-question-input"
                  type="text"
                  className="text-input"
                  value={activeSession.customQuestion}
                  onChange={(e) =>
                    updateSession({
                      customQuestion: e.target.value,
                      selectedQuestionId:
                        pack?.questions.find((x) => x.question === e.target.value)?.question_id ??
                        "custom",
                    })
                  }
                  placeholder="Ask any multi-table analytics, margin, churn, or AI.FORECAST question..."
                />
              </div>
            </div>

            <div className="control-bar-flush">
              <div className="control-group">
                <label className="control-label" htmlFor="analyst-engine">
                  SQL Engine
                </label>
                <select
                  id="analyst-engine"
                  className="select-control"
                  value={engineId}
                  onChange={(e) =>
                    setEngineId(e.target.value as "adk_self_correcting_loop" | "single_shot_sql_baseline")
                  }
                >
                  {(meta?.engines ?? []).map((eng) => (
                    <option key={eng.engine_id} value={eng.engine_id}>
                      {eng.display_name}
                    </option>
                  ))}
                </select>
              </div>

              <div className="control-group">
                <label className="control-label" htmlFor="analyst-judge">
                  Independent Judge (judge ≠ synthesis)
                </label>
                <select
                  id="analyst-judge"
                  className="select-control"
                  value={judgeModel}
                  onChange={(e) => setJudgeModel(e.target.value)}
                >
                  {judgeOptions.map((m) => (
                    <option key={m.model_id} value={m.model_id}>
                      {m.display_name}
                    </option>
                  ))}
                  <option value="">Skip Independent Judge (Fastest)</option>
                </select>
              </div>

              <button
                type="button"
                data-testid="run-analysis-btn"
                className="btn btn-primary"
                onClick={handleRun}
                disabled={running || !pack}
              >
                <Play size={14} aria-hidden="true" />
                {running ? "Running LoopAgent..." : "Run Lakehouse Analysis"}
              </button>
            </div>
          </section>

          {activeSession.error && (
            <div className="banner banner-danger" role="alert">
              <span>{activeSession.error}</span>
            </div>
          )}

          <section className="card stack-sm" aria-label="ADK LoopAgent self-correction trace">
            <div className="card-header">
              <h2 className="card-title">
                <Sparkles size={14} aria-hidden="true" />
                Live ADK 2.16 Self-Correcting LoopAgent Rail (Max 3 Iterations)
              </h2>
              {res && (
                <span className={`badge ${res.final_status === "CRITIQUE_PASSED" ? "badge-verified" : "badge-danger"}`}>
                  {res.final_status}
                </span>
              )}
            </div>
            <LoopRail stages={activeSession.stages} running={running} />
          </section>

          {res && (
            <>
              <section className="card stack-sm" aria-label="Verified executive narrative">
                <div className="card-header">
                  <h2 className="card-title">Verified Executive Brief (Zero Hallucinated Totals)</h2>
                  {res.judge_scores && (
                    <div className="row-wrap">
                      <span className="badge badge-verified">
                        Judge Composite: {formatPercent(res.judge_scores.composite_score)}
                      </span>
                      <span className="badge">
                        Judge {formatUsd(res.judge_scores.judge_cost_usd)} ({res.judge_scores.judge_model})
                      </span>
                    </div>
                  )}
                </div>
                <div className="narrative-box">
                  <div>{res.narrative}</div>
                  {res.key_findings.length > 0 && (
                    <ul className="finding-list">
                      {res.key_findings.map((f, i) => (
                        <li key={i}>{f}</li>
                      ))}
                    </ul>
                  )}
                </div>
                <DataChart spec={res.chart_spec} rows={res.rows} />
              </section>

              <SQLInspector result={res} packTitle={pack?.title ?? "Lakehouse Analysis"} />

              {cols.length > 0 && (
                <section className="card stack-sm" aria-label="Query results table">
                  <div className="card-header">
                    <h2 className="card-title">
                      <TableIcon size={14} aria-hidden="true" />
                      Verified BigQuery Result Rows ({res.rows.length})
                    </h2>
                  </div>
                  <div className="table-wrap">
                    <table className="data-table">
                      <thead>
                        <tr>
                          {cols.map((c) => (
                            <th key={c}>{c}</th>
                          ))}
                        </tr>
                      </thead>
                      <tbody>
                        {res.rows.slice(0, 20).map((row, idx) => (
                          <tr key={idx}>
                            {cols.map((c) => (
                              <td key={c} className={typeof row[c] === "number" ? "mono" : ""}>
                                {row[c] === null || row[c] === undefined ? "—" : String(row[c])}
                              </td>
                            ))}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </section>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
}
