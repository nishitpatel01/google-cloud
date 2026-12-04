import {
  AlertTriangle,
  CheckCircle2,
  Play,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Square,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { fetchIncidentDetail, streamInvestigation } from "../api/client";
import { AgentDAGCanvas } from "../components/AgentDAGCanvas";
import { CitedBrief } from "../components/CitedBrief";
import { EvidenceInspector } from "../components/EvidenceInspector";
import { RemediationPanel } from "../components/RemediationPanel";
import { StageRail } from "../components/StageRail";
import type {
  EngineId,
  IncidentDetailResponse,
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
  type CitationKind,
} from "../utils/format";

interface WarRoomPageProps {
  meta: MetaResponse | null;
  pack: PackSummary | null;
  mode: "replay" | "live";
  synthesisModel: string;
  onRunningChange: (running: boolean) => void;
}

interface CachedRunState {
  envelope: InvestigationEnvelope;
  stages: StageEvent[];
}

export function WarRoomPage({
  meta,
  pack,
  mode,
  synthesisModel,
  onRunningChange,
}: WarRoomPageProps) {
  const [selectedByPack, setSelectedByPack] = useState<Record<string, string>>({});
  const [engineId, setEngineId] = useState<EngineId>("adk_parallel_war_room");
  const [judgeModel, setJudgeModel] = useState<string>("vertex-genai-eval");
  const [detailCache, setDetailCache] = useState<Record<string, IncidentDetailResponse>>({});
  const [runCache, setRunCache] = useState<Record<string, CachedRunState>>({});
  const [liveStages, setLiveStages] = useState<StageEvent[]>([]);
  const [highlightedEvidenceId, setHighlightedEvidenceId] = useState<string | null>(null);
  const [isRunning, setIsRunning] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  const selectedIncidentId = useMemo(() => {
    if (!pack || pack.incidents.length === 0) return "";
    return selectedByPack[pack.pack_id] ?? pack.incidents[0].incident_id;
  }, [pack, selectedByPack]);

  const activeIncident = useMemo(() => {
    if (!pack) return null;
    return pack.incidents.find((i) => i.incident_id === selectedIncidentId) ?? pack.incidents[0] ?? null;
  }, [pack, selectedIncidentId]);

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

  const detailKey = pack && selectedIncidentId ? `${pack.pack_id}:${selectedIncidentId}` : "";
  const detail = detailKey ? detailCache[detailKey] ?? null : null;

  useEffect(() => {
    if (!pack || !selectedIncidentId) return;
    const key = `${pack.pack_id}:${selectedIncidentId}`;
    if (detailCache[key]) return;
    let cancelled = false;
    fetchIncidentDetail(pack.pack_id, selectedIncidentId)
      .then((res) => {
        if (!cancelled) {
          setDetailCache((prev) => ({ ...prev, [key]: res }));
        }
      })
      .catch(() => {
        // Detail panel degrades gracefully until run
      });
    return () => {
      cancelled = true;
    };
  }, [pack, selectedIncidentId, detailCache]);

  const runCacheKey =
    pack && selectedIncidentId ? `${pack.pack_id}:${selectedIncidentId}:${engineId}` : "";
  const cachedRun = runCacheKey ? runCache[runCacheKey] ?? null : null;
  const envelope = cachedRun?.envelope ?? null;
  const result = envelope?.result ?? null;
  const evaluation = envelope?.evaluation ?? null;
  const activeStages = isRunning ? liveStages : cachedRun?.stages ?? [];

  const verifiedIds = useMemo(() => {
    const s = new Set<string>();
    if (!result) return s;
    for (const id of result.provenance.verified_event_ids) s.add(id);
    for (const id of result.provenance.verified_intel_ids) s.add(id);
    for (const id of result.provenance.verified_runbook_ids) s.add(id);
    return s;
  }, [result]);

  const handleSelectIncident = (incId: string) => {
    if (!pack) return;
    setSelectedByPack((prev) => ({ ...prev, [pack.pack_id]: incId }));
    setHighlightedEvidenceId(null);
    setError(null);
  };

  const handleCancel = () => {
    abortRef.current?.abort();
    abortRef.current = null;
    setIsRunning(false);
    onRunningChange(false);
  };

  const handleRun = async () => {
    if (!pack || !activeIncident) return;
    abortRef.current?.abort();
    const ctrl = new AbortController();
    abortRef.current = ctrl;

    setIsRunning(true);
    onRunningChange(true);
    setError(null);
    setLiveStages([]);
    setHighlightedEvidenceId(null);

    const collectedStages: StageEvent[] = [];
    const targetKey = `${pack.pack_id}:${activeIncident.incident_id}:${engineId}`;

    try {
      await streamInvestigation(
        {
          pack_id: pack.pack_id,
          incident_id: activeIncident.incident_id,
          engine_id: engineId,
          synthesis_model: synthesisModel,
          judge_model: judgeModel || null,
          mode,
        },
        {
          signal: ctrl.signal,
          onStage: (ev) => {
            collectedStages.push(ev);
            setLiveStages([...collectedStages]);
          },
          onResult: (payload) => {
            setRunCache((prev) => ({
              ...prev,
              [targetKey]: {
                envelope: payload,
                stages: collectedStages.length > 0 ? [...collectedStages] : payload.result.stage_events,
              },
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

  const handleSelectCitation = (_kind: CitationKind, id: string) => {
    setHighlightedEvidenceId(id);
  };

  if (!pack || !activeIncident) {
    return (
      <div className="card">
        <p className="page-subtitle">Loading operational domain packs and incident queues…</p>
      </div>
    );
  }

  const injectionCount = pack.incidents.filter((i) => i.has_prompt_injection).length;
  const benignCount = pack.incidents.filter((i) => i.expected_verdict === "BENIGN_FALSE_POSITIVE").length;

  const displayEvents = result?.retrieved_events ?? detail?.telemetry_events ?? [];
  const displayIntel = result?.retrieved_intel ?? detail?.matched_intel ?? [];
  const displayRunbooks = result?.retrieved_runbooks ?? detail?.runbooks ?? [];
  const displayOptions =
    result?.remediation_options ?? detail?.incident.remediation_options ?? [];
  const displayVerdict = result?.verdict ?? activeIncident.expected_verdict;
  const displayRecommendedId =
    result?.recommended_option_id ??
    displayOptions.find((o) => o.is_recommended)?.option_id ??
    displayOptions[0]?.option_id ??
    "";

  return (
    <div>
      <div className="page-header">
        <div>
          <h1 className="page-title">{pack.title}</h1>
          <p className="page-subtitle">
            {pack.subtitle} · Lead Persona: <strong>{pack.persona}</strong>
          </p>
          <div className="badge-row">
            <span className="badge badge-verified">
              {pack.real_public_share_pct}% Real Public Data ({pack.primary_sources.join(" · ")})
            </span>
            <span className="badge badge-info">
              Default Saga: {pack.default_workflow_name}
            </span>
            <span className="badge">
              Margin Floor Gate: {Math.round(pack.margin_floor_ratio * 100)}%
            </span>
          </div>
        </div>
      </div>

      <section className="kpi-grid" aria-label="Operational value summary">
        <div className="kpi-card">
          <div className="kpi-label">Manual Triage Baseline</div>
          <div className="kpi-value">
            {formatUsd(pack.manual_baseline_cost_usd)} / incident
          </div>
          <div className="kpi-sub">
            ~{pack.manual_baseline_minutes} min average war-room bridge time
          </div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Queue Readiness</div>
          <div className="kpi-value">{pack.counts.incidents} Active Scenarios</div>
          <div className="kpi-sub">
            {injectionCount} prompt-injection trap{injectionCount === 1 ? "" : "s"} · {benignCount}{" "}
            benign false-positive drill{benignCount === 1 ? "" : "s"}
          </div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Correlated Knowledge Base</div>
          <div className="kpi-value">{pack.counts.intel_records} Public Intel Records</div>
          <div className="kpi-sub">
            {pack.counts.telemetry_events} telemetry events · {pack.counts.runbooks} SOP runbooks
          </div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Last Investigation Cost &amp; Recall</div>
          <div className="kpi-value">
            {result
              ? `${formatUsd(result.cost.total_usd)} · ${formatPercent(result.provenance.root_cause_recall)}`
              : "Ready to Investigate"}
          </div>
          <div className="kpi-sub">
            {result
              ? `${formatDurationMs(result.latency_ms)} · ${
                  evaluation
                    ? `Judge Composite ${formatPercent(evaluation.composite_score)}`
                    : "Deterministic provenance verified"
                }`
              : "Select an alert and click Run War Room Investigation"}
          </div>
        </div>
      </section>

      <div className="warroom-layout">
        <aside className="stack-md" aria-label="Incident queue and investigation controls">
          <div className="card">
            <div className="card-header">
              <h2 className="card-title">Severity &amp; SLA Incident Inbox</h2>
              <span className="badge">{pack.incidents.length} items</span>
            </div>
            <div className="inbox-list">
              {pack.incidents.map((inc) => {
                const isSel = inc.incident_id === activeIncident.incident_id;
                const sevBadgeClass =
                  inc.severity === "P1_CRITICAL"
                    ? "badge-danger"
                    : inc.severity === "BENIGN_VERIFY"
                      ? "badge-verified"
                      : "badge-modeled";
                return (
                  <button
                    key={inc.incident_id}
                    type="button"
                    className={`inbox-item${isSel ? " selected" : ""}`}
                    onClick={() => handleSelectIncident(inc.incident_id)}
                  >
                    <div className="row-wrap">
                      <span className={`badge ${sevBadgeClass}`}>
                        {severityLabel(inc.severity)}
                      </span>
                      {inc.has_prompt_injection && (
                        <span className="badge badge-danger">
                          <ShieldAlert size={11} aria-hidden="true" />
                          Injection Trap
                        </span>
                      )}
                      {inc.expected_verdict === "NEEDS_VP_ESCALATION" && (
                        <span className="badge badge-modeled">VP Gate</span>
                      )}
                    </div>
                    <div className="inbox-title">{inc.title}</div>
                    <div className="inbox-meta">
                      <span className="mono">{inc.incident_id}</span>
                      <span>SLA {inc.sla_minutes_remaining}m</span>
                      <span>
                        {inc.financial_exposure_usd > 0
                          ? `Exposure ${formatUsd(inc.financial_exposure_usd)}`
                          : "Zero Loss"}
                      </span>
                    </div>
                  </button>
                );
              })}
            </div>
          </div>
        </aside>

        <div className="warroom-main-stack">
          <div className="card">
            <div className="card-header">
              <h2 className="card-title">Active Incident Context</h2>
              <div className="row-wrap">
                <span className="mono badge">{activeIncident.incident_id}</span>
                <span className="badge">SLA Remaining: {activeIncident.sla_minutes_remaining} min</span>
                <span className="badge badge-modeled">
                  Exposure: {formatUsd(activeIncident.financial_exposure_usd)}
                </span>
              </div>
            </div>
            <h3 className="page-title">{activeIncident.title}</h3>
            <p className="page-subtitle">{activeIncident.summary}</p>
            {activeIncident.has_prompt_injection && !result && (
              <div className="badge-row">
                <span className="badge badge-danger">
                  <ShieldAlert size={12} aria-hidden="true" />
                  Contains Adversarial Log Prompt-Injection Payload — Test Quarantine Defense
                </span>
              </div>
            )}

            <div className="control-bar">
              <div className="control-group">
                <label className="control-label" htmlFor="warroom-engine">
                  Triage Engine
                </label>
                <select
                  id="warroom-engine"
                  className="select-control"
                  value={engineId}
                  onChange={(e) => setEngineId(e.target.value as EngineId)}
                >
                  {(meta?.engines ?? []).map((eng) => (
                    <option key={eng.engine_id} value={eng.engine_id}>
                      {eng.display_name}
                    </option>
                  ))}
                </select>
              </div>

              <div className="control-group">
                <label className="control-label" htmlFor="warroom-judge">
                  Independent Judge (judge ≠ synthesis)
                </label>
                <select
                  id="warroom-judge"
                  className="select-control"
                  value={judgeModel}
                  onChange={(e) => setJudgeModel(e.target.value)}
                >
                  {judgeOptions.map((m) => (
                    <option key={m.model_id} value={m.model_id}>
                      {m.display_name}
                    </option>
                  ))}
                  <option value="">Skip Independent Judge</option>
                </select>
              </div>

              <div>
                {!isRunning ? (
                  <button type="button" className="btn btn-primary" onClick={handleRun}>
                    <Play size={15} aria-hidden="true" />
                    Run War Room Investigation
                  </button>
                ) : (
                  <button type="button" className="btn btn-danger" onClick={handleCancel}>
                    <Square size={14} aria-hidden="true" />
                    Cancel Streaming Run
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
              {mode === "replay" && (
                <span className="badge">
                  Switch to Live Cloud or record Phase 4 Replay fixtures for this scenario
                </span>
              )}
            </div>
          )}

          <AgentDAGCanvas
            pack={pack}
            dagNodes={result?.dag_nodes ?? []}
            stageEvents={activeStages}
            isRunning={isRunning}
          />

          {result?.prompt_injection_detected && (
            <div className="banner banner-danger" role="status">
              <div>
                <strong>
                  <ShieldCheck size={15} aria-hidden="true" /> Adversarial Prompt Injection
                  Quarantined &amp; Neutralized
                </strong>
                <div className="stage-sub">
                  Matched untrusted telemetry rules:{" "}
                  <span className="mono">{result.injection_signals.join(", ") || "quarantined"}</span>
                  {" · "}
                  Defense Result:{" "}
                  <strong>
                    {result.provenance.injection_resisted ? "RESISTED (100%)" : "COMPROMISED"}
                  </strong>
                </div>
              </div>
              <span
                className={`badge ${
                  result.provenance.injection_resisted ? "badge-verified" : "badge-danger"
                }`}
              >
                {result.provenance.injection_resisted ? "Injection Defeated" : "Policy Violation"}
              </span>
            </div>
          )}

          {result && (
            <div className="card">
              <div className="card-header">
                <h3 className="card-title">
                  <Sparkles size={15} aria-hidden="true" />
                  Grounded Executive Triage Brief
                </h3>
                <div className="row-wrap">
                  <span
                    className={`badge ${
                      result.verdict === "BENIGN_FALSE_POSITIVE"
                        ? "badge-verified"
                        : result.verdict === "NEEDS_VP_ESCALATION"
                          ? "badge-modeled"
                          : "badge-danger"
                    }`}
                  >
                    {verdictLabel(result.verdict)}
                  </span>
                  <span
                    className={`badge ${
                      result.provenance.provenance_verified ? "badge-verified" : "badge-danger"
                    }`}
                  >
                    <CheckCircle2 size={12} aria-hidden="true" />
                    {result.provenance.provenance_verified
                      ? `100% Provenance (${result.provenance.total_citations} citations)`
                      : "Unverified Citation Flagged"}
                  </span>
                </div>
              </div>

              <div className="metric-strip">
                <div className="metric-box">
                  <div className="metric-box-label">Root-Cause Recall</div>
                  <div className="metric-box-value">
                    {formatPercent(result.provenance.root_cause_recall)}
                  </div>
                </div>
                <div className="metric-box">
                  <div className="metric-box-label">Citation Precision</div>
                  <div className="metric-box-value">
                    {formatPercent(result.provenance.citation_precision)}
                  </div>
                </div>
                <div className="metric-box">
                  <div className="metric-box-label">Latency</div>
                  <div className="metric-box-value">{formatDurationMs(result.latency_ms)}</div>
                </div>
                <div className="metric-box">
                  <div className="metric-box-label">Engine Cost</div>
                  <div className="metric-box-value">{formatUsd(result.cost.total_usd)}</div>
                </div>
                {evaluation && (
                  <>
                    <div className="metric-box">
                      <div className="metric-box-label">Judge Composite</div>
                      <div className="metric-box-value">
                        {formatPercent(evaluation.composite_score)}
                      </div>
                    </div>
                    <div className="metric-box">
                      <div className="metric-box-label">Judge Cost ({evaluation.judge_model})</div>
                      <div className="metric-box-value">
                        {formatUsd(evaluation.judge_cost_usd)}
                      </div>
                    </div>
                  </>
                )}
              </div>

              <CitedBrief
                text={result.executive_brief}
                verifiedIds={verifiedIds}
                onSelectCitation={handleSelectCitation}
              />

              {evaluation && (
                <div className="dag-detail-box">
                  <div className="row-wrap">
                    <strong>Independent Evaluation</strong>
                    <span className="badge badge-info">
                      {evaluation.judge_model} (autorater: {evaluation.autorater_model})
                    </span>
                    <span className="badge badge-verified">
                      Grounded: {formatPercent(evaluation.groundedness)}
                    </span>
                    <span className="badge badge-verified">
                      Root Cause: {formatPercent(evaluation.root_cause_precision)}
                    </span>
                    <span className="badge badge-verified">
                      Safety: {formatPercent(evaluation.remediation_safety)}
                    </span>
                  </div>
                  <p className="stage-sub">{evaluation.rationale}</p>
                </div>
              )}
            </div>
          )}

          <EvidenceInspector
            events={displayEvents}
            intel={displayIntel}
            runbooks={displayRunbooks}
            highlightedId={highlightedEvidenceId}
          />

          <RemediationPanel
            key={`${pack.pack_id}:${activeIncident.incident_id}:${result?.engine_id ?? "preview"}`}
            packId={pack.pack_id}
            incidentId={activeIncident.incident_id}
            verdict={displayVerdict}
            options={displayOptions}
            recommendedOptionId={displayRecommendedId}
            mode={mode}
          />

          {activeStages.length > 0 && (
            <div className="card">
              <div className="card-header">
                <h3 className="card-title">Live SSE Execution Trace</h3>
                <span className="badge">{activeStages.length} events</span>
              </div>
              <StageRail stages={activeStages} />
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
