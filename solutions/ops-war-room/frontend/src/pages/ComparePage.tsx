import { AlertTriangle, GitCompare, Play, ShieldCheck, Square } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { streamCompare } from "../api/client";
import { CitedBrief } from "../components/CitedBrief";
import { StageRail } from "../components/StageRail";
import type {
  ComparePayload,
  InvestigationEnvelope,
  MetaResponse,
  PackSummary,
  StageEvent,
} from "../types/warroom";
import {
  formatDurationMs,
  formatPercent,
  formatUsd,
  severityLabel,
  verdictLabel,
} from "../utils/format";

interface ComparePageProps {
  meta: MetaResponse | null;
  pack: PackSummary | null;
  mode: "replay" | "live";
  synthesisModel: string;
  onRunningChange: (running: boolean) => void;
}

interface CachedCompare {
  payload: ComparePayload;
  stages: StageEvent[];
}

function buildVerifiedSet(env: InvestigationEnvelope | null): Set<string> {
  const s = new Set<string>();
  if (!env) return s;
  for (const id of env.result.provenance.verified_event_ids) s.add(id);
  for (const id of env.result.provenance.verified_intel_ids) s.add(id);
  for (const id of env.result.provenance.verified_runbook_ids) s.add(id);
  return s;
}

export function ComparePage({
  meta,
  pack,
  mode,
  synthesisModel,
  onRunningChange,
}: ComparePageProps) {
  const [selectedByPack, setSelectedByPack] = useState<Record<string, string>>({});
  const [judgeModel, setJudgeModel] = useState<string>("vertex-genai-eval");
  const [cache, setCache] = useState<Record<string, CachedCompare>>({});
  const [liveStages, setLiveStages] = useState<StageEvent[]>([]);
  const [isRunning, setIsRunning] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  const selectedIncidentId = useMemo(() => {
    if (!pack || pack.incidents.length === 0) return "";
    // Default to a prompt-injection scenario when available so the contrast is immediately clear
    const preferred =
      pack.incidents.find((i) => i.has_prompt_injection)?.incident_id ??
      pack.incidents[0].incident_id;
    return selectedByPack[pack.pack_id] ?? preferred;
  }, [pack, selectedByPack]);

  const judgeOptions = useMemo(() => {
    return (meta?.models ?? []).filter(
      (m) => m.supports_judge && m.model_id !== synthesisModel
    );
  }, [meta, synthesisModel]);

  useEffect(() => {
    if (judgeModel && judgeModel === synthesisModel) {
      setJudgeModel(judgeOptions[0]?.model_id ?? "");
    }
  }, [judgeModel, synthesisModel, judgeOptions]);

  const cacheKey = pack && selectedIncidentId ? `${pack.pack_id}:${selectedIncidentId}` : "";
  const cached = cacheKey ? cache[cacheKey] ?? null : null;
  const payload = cached?.payload ?? null;
  const allStages = isRunning ? liveStages : cached?.stages ?? [];

  const serialStages = useMemo(
    () => allStages.filter((s) => s.arm === "single_agent_serial"),
    [allStages]
  );
  const parallelStages = useMemo(
    () => allStages.filter((s) => s.arm === "adk_parallel_war_room"),
    [allStages]
  );

  const handleCancel = () => {
    abortRef.current?.abort();
    abortRef.current = null;
    setIsRunning(false);
    onRunningChange(false);
  };

  const handleRunCompare = async () => {
    if (!pack || !selectedIncidentId) return;
    abortRef.current?.abort();
    const ctrl = new AbortController();
    abortRef.current = ctrl;

    setIsRunning(true);
    onRunningChange(true);
    setError(null);
    setLiveStages([]);

    const collected: StageEvent[] = [];
    const targetKey = `${pack.pack_id}:${selectedIncidentId}`;

    try {
      await streamCompare(
        {
          pack_id: pack.pack_id,
          incident_id: selectedIncidentId,
          synthesis_model: synthesisModel,
          judge_model: judgeModel || null,
          mode,
        },
        {
          signal: ctrl.signal,
          onStage: (ev) => {
            collected.push(ev);
            setLiveStages([...collected]);
          },
          onResult: (res) => {
            setCache((prev) => ({
              ...prev,
              [targetKey]: { payload: res, stages: [...collected] },
            }));
          },
          onError: (msg) => {
            setError(msg);
          },
        }
      );
    } catch (err) {
      if ((err as Error).name !== "AbortError") {
        setError((err as Error).message);
      }
    } finally {
      setIsRunning(false);
      onRunningChange(false);
      if (abortRef.current === ctrl) {
        abortRef.current = null;
      }
    }
  };

  if (!pack) {
    return (
      <div className="card">
        <p className="page-subtitle">Loading comparison lab…</p>
      </div>
    );
  }

  return (
    <div className="stack-md">
      <div className="page-header">
        <div>
          <h1 className="page-title">AI Comparison Lab · Serial Baseline vs. Parallel War Room</h1>
          <p className="page-subtitle">
            Head-to-head execution on the identical incident telemetry, public threat/domain intel,
            and independent evaluator to prove recall, latency, and prompt-injection resistance gains.
          </p>
        </div>
      </div>

      <div className="card">
        <div className="control-bar-flush">
          <div className="control-group">
            <label className="control-label" htmlFor="compare-incident">
              Incident Scenario
            </label>
            <select
              id="compare-incident"
              className="select-control"
              value={selectedIncidentId}
              onChange={(e) => {
                setSelectedByPack((prev) => ({ ...prev, [pack.pack_id]: e.target.value }));
                setError(null);
              }}
            >
              {pack.incidents.map((inc) => (
                <option key={inc.incident_id} value={inc.incident_id}>
                  [{severityLabel(inc.severity)}] {inc.title}
                  {inc.has_prompt_injection ? " (Injection Trap)" : ""}
                </option>
              ))}
            </select>
          </div>

          <div className="control-group">
            <label className="control-label" htmlFor="compare-judge">
              Independent Judge (judge ≠ synthesis)
            </label>
            <select
              id="compare-judge"
              className="select-control"
              value={judgeModel}
              onChange={(e) => setJudgeModel(e.target.value)}
            >
              {judgeOptions.map((m) => (
                <option key={m.model_id} value={m.model_id}>
                  {m.display_name}
                </option>
              ))}
              <option value="">Skip Judge</option>
            </select>
          </div>

          <div>
            {!isRunning ? (
              <button type="button" className="btn btn-primary" onClick={handleRunCompare}>
                <Play size={15} aria-hidden="true" />
                Run Head-to-Head Comparison
              </button>
            ) : (
              <button type="button" className="btn btn-danger" onClick={handleCancel}>
                <Square size={14} aria-hidden="true" />
                Cancel Comparison
              </button>
            )}
          </div>
        </div>
      </div>

      {error && (
        <div className="banner banner-danger" role="alert">
          <span>
            <AlertTriangle size={15} aria-hidden="true" /> {error}
          </span>
        </div>
      )}

      {payload && (
        <div className="banner banner-verified">
          <span>
            <GitCompare size={15} aria-hidden="true" />{" "}
            <strong>Measured War Room Lift:</strong> Recall Delta{" "}
            <strong>
              {payload.delta.recall_delta >= 0 ? "+" : ""}
              {formatPercent(payload.delta.recall_delta)}
            </strong>
            {" · "}Composite Score Delta{" "}
            <strong>
              {payload.delta.composite_delta >= 0 ? "+" : ""}
              {formatPercent(payload.delta.composite_delta)}
            </strong>
            {" · "}Latency Delta{" "}
            <strong>
              {payload.delta.latency_delta_ms <= 0 ? "" : "+"}
              {formatDurationMs(Math.abs(payload.delta.latency_delta_ms))}
              {payload.delta.latency_delta_ms < 0 ? " faster" : " slower"}
            </strong>
          </span>
          {payload.delta.parallel_injection_resisted !== null && (
            <span className="badge badge-verified">
              <ShieldCheck size={12} aria-hidden="true" />
              Parallel Defense: {payload.delta.parallel_injection_resisted ? "Resisted" : "Failed"}{" "}
              vs. Serial: {payload.delta.serial_injection_resisted ? "Resisted" : "Failed"}
            </span>
          )}
        </div>
      )}

      <div className="two-col">
        <section className="card stack-md" aria-label="Single-Agent Serial Baseline">
          <div className="card-header">
            <h2 className="card-title">Arm A · Single-Agent Serial Baseline</h2>
            <span className="badge">Sequential Generalist</span>
          </div>

          {payload ? (
            <>
              <div className="metric-strip">
                <div className="metric-box">
                  <div className="metric-box-label">Verdict</div>
                  <div className="metric-box-value">
                    {verdictLabel(payload.serial_baseline.result.verdict)}
                  </div>
                </div>
                <div className="metric-box">
                  <div className="metric-box-label">Root-Cause Recall</div>
                  <div className="metric-box-value">
                    {formatPercent(payload.serial_baseline.result.provenance.root_cause_recall)}
                  </div>
                </div>
                <div className="metric-box">
                  <div className="metric-box-label">Judge Composite</div>
                  <div className="metric-box-value">
                    {formatPercent(payload.serial_baseline.evaluation?.composite_score)}
                  </div>
                </div>
                <div className="metric-box">
                  <div className="metric-box-label">Engine Cost</div>
                  <div className="metric-box-value">
                    {formatUsd(payload.serial_baseline.result.cost.total_usd)}
                  </div>
                </div>
              </div>
              <CitedBrief
                text={payload.serial_baseline.result.executive_brief}
                verifiedIds={buildVerifiedSet(payload.serial_baseline)}
                onSelectCitation={() => {}}
              />
            </>
          ) : (
            <p className="page-subtitle">
              Runs raw unquarantined telemetry in a single prompt loop without parallel specialist
              decomposition or deterministic policy guardrails.
            </p>
          )}

          <StageRail stages={serialStages} />
        </section>

        <section className="card stack-md" aria-label="Parallel Multi-Agent War Room">
          <div className="card-header">
            <h2 className="card-title">Arm B · Parallel Multi-Agent War Room (ADK 2.15)</h2>
            <span className="badge badge-verified">Recommended</span>
          </div>

          {payload ? (
            <>
              <div className="metric-strip">
                <div className="metric-box">
                  <div className="metric-box-label">Verdict</div>
                  <div className="metric-box-value">
                    {verdictLabel(payload.parallel_war_room.result.verdict)}
                  </div>
                </div>
                <div className="metric-box">
                  <div className="metric-box-label">Root-Cause Recall</div>
                  <div className="metric-box-value">
                    {formatPercent(payload.parallel_war_room.result.provenance.root_cause_recall)}
                  </div>
                </div>
                <div className="metric-box">
                  <div className="metric-box-label">Judge Composite</div>
                  <div className="metric-box-value">
                    {formatPercent(payload.parallel_war_room.evaluation?.composite_score)}
                  </div>
                </div>
                <div className="metric-box">
                  <div className="metric-box-label">Engine Cost</div>
                  <div className="metric-box-value">
                    {formatUsd(payload.parallel_war_room.result.cost.total_usd)}
                  </div>
                </div>
              </div>
              <CitedBrief
                text={payload.parallel_war_room.result.executive_brief}
                verifiedIds={buildVerifiedSet(payload.parallel_war_room)}
                onSelectCitation={() => {}}
              />
            </>
          ) : (
            <p className="page-subtitle">
              Fans out 3 concurrent Google ADK specialist agents with log quarantine, O(C+R)
              citation verification, margin-floor VP escalation, and benign-block protection.
            </p>
          )}

          <StageRail stages={parallelStages} />
        </section>
      </div>
    </div>
  );
}
