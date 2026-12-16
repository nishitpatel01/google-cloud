import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Download,
  ExternalLink,
  FileText,
  Lock,
  MapPin,
  Play,
  PlusCircle,
  Route,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import {
  approveDispatchPlan,
  draftDispatchPlan,
  publishDispatchPlan,
  streamOptimize,
} from "../api";
import type {
  DemoMode,
  DispatchOptimizationResult,
  DispatchPublishRecord,
  FleetPackDefinition,
  PackSummary,
  RuntimeConfig,
  StageEvent,
  VisitStop,
} from "../types";
import { formatMinHHMM } from "../types";
import { GanttTimelineSVG } from "./GanttTimelineSVG";
import { RouteMapSVG } from "./RouteMapSVG";

interface Props {
  config: RuntimeConfig;
  mode: DemoMode;
  packs: PackSummary[];
  activePack: FleetPackDefinition | null;
  selectedPackId: string;
  onSelectPack: (packId: string) => void;
  onLedgerChanged: () => void;
}

export function DispatchStudioTab({
  config,
  mode,
  packs,
  activePack,
  selectedPackId,
  onSelectPack,
  onLedgerChanged,
}: Props) {
  const synthModels = useMemo(() => config.models.filter((m) => m.supports_synthesis), [config.models]);
  const scenarios = activePack?.scenarios ?? [];

  const [selectedScenarioId, setSelectedScenarioId] = useState<string>("");
  const [synthesisModel, setSynthesisModel] = useState<string>(config.default_synthesis_model);
  const [trafficOverride, setTrafficOverride] = useState<number | null>(null);
  const [noteOverride, setNoteOverride] = useState<string | null>(null);

  const [showInjectForm, setShowInjectForm] = useState(false);
  const [injectPlaceIdx, setInjectPlaceIdx] = useState(1);
  const [injectSkill, setInjectSkill] = useState("");
  const [injectWindowStart, setInjectWindowStart] = useState(780);
  const [injectWindowEnd, setInjectWindowEnd] = useState(960);

  const [resultCache, setResultCache] = useState<Record<string, DispatchOptimizationResult>>({});
  const [stagesCache, setStagesCache] = useState<Record<string, StageEvent[]>>({});
  const [running, setRunning] = useState(false);
  const [error, setError] = useState("");
  const [viewBaseline, setViewBaseline] = useState(false);
  const [selectedVehicleId, setSelectedVehicleId] = useState<string | null>(null);
  const [selectedStopId, setSelectedStopId] = useState<string | null>(null);

  // Two-click SHA-256 publish state
  const [publishRecord, setPublishRecord] = useState<DispatchPublishRecord | null>(null);
  const [dispatcherId, setDispatcherId] = useState("DISP-OPS-01");
  const [approverId, setApproverId] = useState("DISP-LEAD-01");
  const [webhookUrl, setWebhookUrl] = useState("");
  const [publishNotes, setPublishNotes] = useState("");
  const [publishError, setPublishError] = useState("");
  const [publishBusy, setPublishBusy] = useState(false);

  const abortRef = useRef<AbortController | null>(null);
  const autoRanRef = useRef<Set<string>>(new Set());

  // Resolve preferred scenario directly inside useMemo to eliminate any render-0 mismatch
  const activeScenario = useMemo(() => {
    const matched = scenarios.find((s) => s.scenario_id === selectedScenarioId);
    if (matched) return matched;
    const preferred =
      scenarios.find((s) => s.urgent_stop !== null && s.expected_state === "DISPATCH_OPTIMIZED_FEASIBLE") ??
      scenarios.find((s) => s.expected_state === "DISPATCH_OPTIMIZED_FEASIBLE") ??
      scenarios[0] ??
      null;
    return preferred;
  }, [scenarios, selectedScenarioId]);

  const cacheKey = activeScenario ? `${selectedPackId}::${activeScenario.scenario_id}` : "";
  const result = cacheKey ? (resultCache[cacheKey] ?? null) : null;
  const stages = cacheKey ? (stagesCache[cacheKey] ?? []) : [];

  const effectiveTraffic = trafficOverride ?? activeScenario?.traffic_multiplier ?? 1.0;
  const effectiveNote = noteOverride ?? activeScenario?.dispatch_note ?? "";

  const runOptimize = useCallback(
    async (opts?: { extraStop?: VisitStop; scenarioIdOverride?: string; packIdOverride?: string }) => {
      const pid = opts?.packIdOverride ?? selectedPackId;
      const sc =
        opts?.scenarioIdOverride
          ? scenarios.find((s) => s.scenario_id === opts.scenarioIdOverride) ?? activeScenario
          : activeScenario;
      if (!pid || !sc) return;

      const key = `${pid}::${sc.scenario_id}`;
      abortRef.current?.abort();
      const ctrl = new AbortController();
      abortRef.current = ctrl;

      setRunning(true);
      setError("");
      setPublishRecord(null);
      setPublishError("");
      setViewBaseline(false);
      setSelectedVehicleId(null);
      setSelectedStopId(null);
      setStagesCache((prev) => ({ ...prev, [key]: [] }));

      const sendTraffic =
        trafficOverride !== null && Math.abs(trafficOverride - sc.traffic_multiplier) > 0.001
          ? trafficOverride
          : undefined;
      const sendNote =
        noteOverride !== null && noteOverride !== sc.dispatch_note ? noteOverride : undefined;

      try {
        await streamOptimize(
          {
            pack_id: pid,
            scenario_id: sc.scenario_id,
            synthesis_model: synthesisModel,
            mode,
            traffic_multiplier: sendTraffic,
            dispatch_note: sendNote,
            extra_stop: opts?.extraStop,
          },
          {
            onStage: (ev) =>
              setStagesCache((prev) => ({ ...prev, [key]: [...(prev[key] ?? []), ev] })),
            onResult: (res) => {
              setResultCache((prev) => ({ ...prev, [key]: res }));
              onLedgerChanged();
            },
            onError: (detail) => setError(detail),
          },
          ctrl.signal
        );
      } catch (err) {
        if ((err as Error).name !== "AbortError") {
          setError(err instanceof Error ? err.message : String(err));
        }
      } finally {
        setRunning(false);
      }
    },
    [selectedPackId, scenarios, activeScenario, synthesisModel, mode, trafficOverride, noteOverride, onLedgerChanged]
  );

  // Auto-run preferred scenario once per pack/scenario in Replay mode for zero-empty-state launch
  useEffect(() => {
    if (!activePack || !activeScenario || mode !== "replay") return;
    const key = `${activePack.pack_id}::${activeScenario.scenario_id}`;
    if (autoRanRef.current.has(key) || resultCache[key]) return;
    autoRanRef.current.add(key);
    void runOptimize({ packIdOverride: activePack.pack_id, scenarioIdOverride: activeScenario.scenario_id });
  }, [activePack, activeScenario, mode, resultCache, runOptimize]);

  const handleSelectScenario = (sid: string) => {
    setSelectedScenarioId(sid);
    setTrafficOverride(null);
    setNoteOverride(null);
    setPublishRecord(null);
    setPublishError("");
    setSelectedStopId(null);
    setSelectedVehicleId(null);
    setViewBaseline(false);
  };

  const handleInjectUrgent = () => {
    if (!activePack || activePack.places.length === 0) return;
    const place = activePack.places[Math.min(injectPlaceIdx, activePack.places.length - 1)];
    const skills = injectSkill.trim() ? [injectSkill.trim().toUpperCase()] : [];
    const extra: VisitStop = {
      stop_id: "URG-LIVE",
      title: `URGENT: Ad-Hoc Dispatch (${place.name.slice(0, 26)})`,
      location_id: `adhoc_${place.place_id.slice(0, 12)}`,
      location_name: place.name,
      address: place.address,
      lat: place.lat,
      lng: place.lng,
      google_maps_uri: place.google_maps_uri,
      window_open_min: injectWindowStart,
      window_close_min: injectWindowEnd,
      place_open_min: place.open_min,
      place_close_min: place.close_min,
      service_min: 30,
      load_kg: 10,
      required_skills: skills,
      priority: "URGENT",
      notes: "Ad-hoc urgent stop injected from Dispatch Studio.",
      is_urgent_insertion: true,
      provenance: "REAL_PUBLIC_PLACES",
    };
    void runOptimize({ extraStop: extra });
  };

  const handleDraft = async () => {
    if (!result || !activeScenario) return;
    setPublishBusy(true);
    setPublishError("");
    try {
      const rec = await draftDispatchPlan({
        run_id: result.run_id,
        pack_id: result.pack_id,
        scenario_id: result.scenario_id,
        dispatcher_id: dispatcherId,
        routes: result.routes,
        violation_count: result.verdict.violation_count,
        dispatcher_notes: publishNotes || `Verified ${result.comparison.optimized_total_miles.toFixed(2)} mi plan.`,
      });
      setPublishRecord(rec);
      onLedgerChanged();
    } catch (err) {
      setPublishError(err instanceof Error ? err.message : String(err));
    } finally {
      setPublishBusy(false);
    }
  };

  const handleApprove = async () => {
    if (!publishRecord) return;
    setPublishBusy(true);
    setPublishError("");
    try {
      const rec = await approveDispatchPlan(publishRecord.publish_id, {
        approver_id: approverId,
        payload_sha256: publishRecord.payload_sha256,
        approval_token: publishRecord.approval_token,
      });
      setPublishRecord(rec);
      onLedgerChanged();
    } catch (err) {
      setPublishError(err instanceof Error ? err.message : String(err));
    } finally {
      setPublishBusy(false);
    }
  };

  const handlePublish = async () => {
    if (!publishRecord) return;
    setPublishBusy(true);
    setPublishError("");
    try {
      const rec = await publishDispatchPlan(publishRecord.publish_id, {
        payload_sha256: publishRecord.payload_sha256,
        approval_token: publishRecord.approval_token,
        webhook_url: webhookUrl,
      });
      setPublishRecord(rec);
      onLedgerChanged();
    } catch (err) {
      setPublishError(err instanceof Error ? err.message : String(err));
    } finally {
      setPublishBusy(false);
    }
  };

  const displayRoutes = result ? (viewBaseline && result.baseline_routes.length > 0 ? result.baseline_routes : result.routes) : [];
  const unassignedStops = useMemo(() => {
    if (!result || !activePack) return [];
    const ids = new Set(result.unassigned_stop_ids);
    const out: VisitStop[] = [];
    for (const s of activePack.stops) {
      if (ids.has(s.stop_id)) out.push(s);
    }
    if (activeScenario?.urgent_stop && ids.has(activeScenario.urgent_stop.stop_id)) {
      out.push(activeScenario.urgent_stop);
    }
    return out;
  }, [result, activePack, activeScenario]);

  const verdictClass = !result
    ? "verdict-idle"
    : result.decision_state === "DISPATCH_OPTIMIZED_FEASIBLE"
      ? "verdict-feasible"
      : result.decision_state === "POLICY_BLOCKED_INJECTION"
        ? "verdict-blocked"
        : "verdict-conflict";

  const activeUnits = useMemo(() => {
    if (!activePack) return [];
    if (!activeScenario || activeScenario.active_vehicle_ids.length === 0) return activePack.vehicles;
    const set = new Set(activeScenario.active_vehicle_ids);
    return activePack.vehicles.filter((v) => set.has(v.vehicle_id));
  }, [activePack, activeScenario]);

  const allPackSkills = useMemo(() => {
    if (!activePack) return [];
    return Array.from(new Set(activePack.vehicles.flatMap((v) => v.skills))).sort();
  }, [activePack]);

  return (
    <div className="studio-grid">
      {/* ── LEFT PANE: Fleet Pack, Scenarios & Controls ── */}
      <aside className="stack-md">
        <div className="card card-compact stack-sm">
          <label className="section-label" htmlFor="studio-pack">Industry Pack (Real eCFR + Maps)</label>
          <select
            id="studio-pack"
            className="select"
            value={selectedPackId}
            onChange={(e) => {
              onSelectPack(e.target.value);
              setSelectedScenarioId("");
              setTrafficOverride(null);
              setNoteOverride(null);
              setPublishRecord(null);
            }}
          >
            {packs.map((p) => (
              <option key={p.pack_id} value={p.pack_id}>
                {p.title}
              </option>
            ))}
          </select>
          {activePack && <p className="muted">{activePack.summary}</p>}
        </div>

        <div className="card card-compact stack-sm">
          <span className="section-label">Curated Dispatch Scenarios ({scenarios.length})</span>
          {scenarios.map((sc) => {
            const isSel = activeScenario?.scenario_id === sc.scenario_id;
            const pillCls =
              sc.expected_state === "DISPATCH_OPTIMIZED_FEASIBLE"
                ? "pill pill-sage"
                : sc.expected_state === "POLICY_BLOCKED_INJECTION"
                  ? "pill pill-violet"
                  : "pill pill-crimson";
            return (
              <button
                key={sc.scenario_id}
                type="button"
                className={`scenario-btn${isSel ? " active" : ""}`}
                onClick={() => handleSelectScenario(sc.scenario_id)}
              >
                <div className="row-between">
                  <span className="mono muted">{sc.scenario_id}</span>
                  <span className={pillCls}>{sc.priority}</span>
                </div>
                <div className="scenario-title">{sc.title}</div>
                <div className="muted">
                  Traffic {sc.traffic_multiplier.toFixed(2)}× ·{" "}
                  {sc.expected_state === "DISPATCH_OPTIMIZED_FEASIBLE"
                    ? "Feasible"
                    : sc.expected_state === "POLICY_BLOCKED_INJECTION"
                      ? "Injection Trap"
                      : "Conflict Hold"}
                </div>
              </button>
            );
          })}
        </div>

        <div className="card card-compact stack-sm">
          <label className="section-label" htmlFor="studio-model">Synthesis Model (Gemini 4)</label>
          <select
            id="studio-model"
            className="select"
            value={synthesisModel}
            onChange={(e) => setSynthesisModel(e.target.value)}
          >
            {synthModels.map((m) => (
              <option key={m.model_id} value={m.model_id}>
                {m.display_name}
              </option>
            ))}
          </select>

          <label className="section-label" htmlFor="studio-traffic">
            Traffic Surge Multiplier: {effectiveTraffic.toFixed(2)}×
          </label>
          <input
            id="studio-traffic"
            type="range"
            min={1.0}
            max={2.0}
            step={0.05}
            className="range-input"
            value={effectiveTraffic}
            onChange={(e) => setTrafficOverride(Number(e.target.value))}
          />

          <label className="section-label" htmlFor="studio-note">Dispatch / Manifest Note</label>
          <textarea
            id="studio-note"
            className="textarea"
            value={effectiveNote}
            onChange={(e) => setNoteOverride(e.target.value)}
          />

          <button
            type="button"
            className="btn btn-primary btn-block"
            disabled={running || !activeScenario}
            onClick={() => void runOptimize()}
          >
            <Play size={14} /> {running ? "Optimizing Dispatch…" : "Optimize & Verify Dispatch"}
          </button>

          <button
            type="button"
            className="btn btn-block"
            onClick={() => setShowInjectForm((v) => !v)}
          >
            <PlusCircle size={14} /> {showInjectForm ? "Hide Urgent Visit Form" : "Inject Urgent Visit"}
          </button>

          {showInjectForm && activePack && (
            <div className="unit-card stack-sm">
              <label className="section-label" htmlFor="inj-place">Grounded Location</label>
              <select
                id="inj-place"
                className="select"
                value={injectPlaceIdx}
                onChange={(e) => setInjectPlaceIdx(Number(e.target.value))}
              >
                {activePack.places.map((pl, idx) => (
                  <option key={pl.place_id} value={idx}>
                    {pl.name}
                  </option>
                ))}
              </select>
              <label className="section-label" htmlFor="inj-skill">Required Skill (optional)</label>
              <select
                id="inj-skill"
                className="select"
                value={injectSkill}
                onChange={(e) => setInjectSkill(e.target.value)}
              >
                <option value="">Any qualified unit</option>
                {allPackSkills.map((sk) => (
                  <option key={sk} value={sk}>
                    {sk}
                  </option>
                ))}
              </select>
              <div className="form-grid">
                <div>
                  <label className="section-label" htmlFor="inj-ws">Win Open</label>
                  <input
                    id="inj-ws"
                    type="number"
                    className="input"
                    value={injectWindowStart}
                    onChange={(e) => setInjectWindowStart(Number(e.target.value) || 780)}
                  />
                </div>
                <div>
                  <label className="section-label" htmlFor="inj-we">Win Close</label>
                  <input
                    id="inj-we"
                    type="number"
                    className="input"
                    value={injectWindowEnd}
                    onChange={(e) => setInjectWindowEnd(Number(e.target.value) || 960)}
                  />
                </div>
              </div>
              <button
                type="button"
                className="btn btn-sage btn-block"
                disabled={running}
                onClick={handleInjectUrgent}
              >
                <Sparkles size={13} /> Insert &amp; Re-Optimize
              </button>
            </div>
          )}
        </div>

        <div className="card card-compact stack-sm">
          <span className="section-label">Active Shift Units ({activeUnits.length})</span>
          {activeUnits.map((v, idx) => (
            <div key={v.vehicle_id} className="unit-card">
              <div className="row-between">
                <span className="row-wrap">
                  <span className={`swatch swatch-${idx % 6}`} />
                  <strong>{v.vehicle_id}</strong>
                </span>
                <span className="muted mono">
                  {formatMinHHMM(v.shift_start_min)}–{formatMinHHMM(v.shift_end_min)}
                </span>
              </div>
              <div className="muted">
                {v.name} · {v.capacity_kg} kg
              </div>
              <div className="row-wrap">
                {v.skills.map((sk) => (
                  <span key={sk} className="pill">
                    {sk}
                  </span>
                ))}
              </div>
            </div>
          ))}
        </div>
      </aside>

      {/* ── CENTER PANE: Verdict, KPIs, Mercator SVG Map & Gantt Timeline ── */}
      <section className="stack-md">
        <div className={`verdict-banner ${verdictClass}`}>
          <div>
            <h2 className="verdict-heading">
              {!result && <Route size={18} />}
              {result?.decision_state === "DISPATCH_OPTIMIZED_FEASIBLE" && <CheckCircle2 size={18} />}
              {result?.decision_state === "FEASIBILITY_HOLD_CONFLICT" && <AlertTriangle size={18} />}
              {result?.decision_state === "POLICY_BLOCKED_INJECTION" && <ShieldAlert size={18} />}
              {result ? result.decision_state.replace(/_/g, " ") : activeScenario?.title || "Ready to Optimize"}
            </h2>
            <div className="muted">
              {result
                ? result.verdict.reasons[0]
                : "Select a scenario and click Optimize & Verify Dispatch."}
            </div>
          </div>
          <div className="row-wrap">
            <span className="pill pill-sage">
              <ShieldCheck size={12} /> allow_constraint_violation=false
            </span>
            {result && <span className="pill mono">{result.matrix_source}</span>}
          </div>
        </div>

        {error && <div className="notice-box notice-error">{error}</div>}

        <div className="kpi-grid">
          <div className="kpi-tile">
            <div className="kpi-label">Optimized Miles</div>
            <div className="kpi-value mono">
              {result ? `${result.comparison.optimized_total_miles.toFixed(2)} mi` : "—"}
            </div>
            <div className="kpi-sub">
              Baseline: {result ? `${result.comparison.baseline_total_miles.toFixed(2)} mi` : "—"}
            </div>
          </div>
          <div className="kpi-tile">
            <div className="kpi-label">Miles Saved</div>
            <div className="kpi-value mono">
              {result ? `${result.comparison.miles_saved.toFixed(2)} mi` : "—"}
            </div>
            <div className="kpi-sub">
              {result ? `${result.comparison.miles_saved_pct.toFixed(1)}% reduction` : "—"}
            </div>
          </div>
          <div className="kpi-tile">
            <div className="kpi-label">Drive &amp; Cost Saved</div>
            <div className="kpi-value mono">
              {result ? `${result.comparison.drive_min_saved.toFixed(1)} min` : "—"}
            </div>
            <div className="kpi-sub">
              {result ? `$${result.comparison.cost_saved_usd.toFixed(2)} shift savings` : "—"}
            </div>
          </div>
          <div className="kpi-tile">
            <div className="kpi-label">Violations / Citations</div>
            <div className="kpi-value mono">
              {result ? `${result.verdict.violation_count} / ${result.maps_citations.length}` : "—"}
            </div>
            <div className="kpi-sub">
              Policy cite prec: {result ? `${(result.verdict.citation_precision * 100).toFixed(0)}%` : "—"}
            </div>
          </div>
        </div>

        <div className="card stack-sm">
          <div className="row-between">
            <h3 className="card-title">
              <MapPin size={15} /> Interactive Mercator Route Map (Strict-CSP SVG)
            </h3>
            <div className="segmented" role="group" aria-label="Route view mode">
              <button
                type="button"
                className={`seg-btn${!viewBaseline ? " active" : ""}`}
                onClick={() => setViewBaseline(false)}
              >
                Optimized
              </button>
              <button
                type="button"
                className={`seg-btn${viewBaseline ? " active" : ""}`}
                disabled={!result || result.baseline_routes.length === 0}
                onClick={() => setViewBaseline(true)}
              >
                Baseline
              </button>
            </div>
          </div>

          {displayRoutes.length > 0 && (
            <div className="row-wrap">
              <button
                type="button"
                className={`btn btn-sm${selectedVehicleId === null ? " btn-primary" : ""}`}
                onClick={() => setSelectedVehicleId(null)}
              >
                All Units
              </button>
              {displayRoutes.map((r, idx) => (
                <button
                  key={r.vehicle_id}
                  type="button"
                  className={`btn btn-sm${selectedVehicleId === r.vehicle_id ? " btn-primary" : ""}`}
                  onClick={() => setSelectedVehicleId(selectedVehicleId === r.vehicle_id ? null : r.vehicle_id)}
                >
                  <span className={`swatch swatch-${idx % 6}`} />
                  {r.vehicle_id} ({r.stops.length})
                </button>
              ))}
            </div>
          )}

          <RouteMapSVG
            metroArea={activePack?.metro_area ?? "Metro"}
            routes={displayRoutes}
            isBaseline={viewBaseline}
            selectedVehicleId={selectedVehicleId}
            selectedStopId={selectedStopId}
            unassignedStops={unassignedStops}
            onSelectStop={setSelectedStopId}
          />
        </div>

        <div className="card stack-sm">
          <h3 className="card-title">
            <Route size={15} /> Staff &amp; Vehicle Gantt Shift Timeline
          </h3>
          <GanttTimelineSVG
            routes={displayRoutes}
            selectedVehicleId={selectedVehicleId}
            selectedStopId={selectedStopId}
            onSelectStop={setSelectedStopId}
          />
        </div>
      </section>

      {/* ── RIGHT PANE: Telemetry, Rationale, Citations & Two-Click Publish ── */}
      <aside className="stack-md studio-right">
        <div className="card card-compact stack-sm">
          <h3 className="card-title">
            <Sparkles size={15} /> Grounded Dispatch Rationale
          </h3>
          {result ? (
            <>
              <p className="summary-text">{result.executive_summary}</p>
              <div className="row-wrap">
                <span className="pill mono">Engine ${result.engine_cost_usd.toFixed(5)}</span>
                <span className="pill mono">Maps ${result.maps_cost_usd.toFixed(4)}</span>
                <span className="pill mono">{result.latency_ms} ms</span>
              </div>
            </>
          ) : (
            <p className="muted">Waiting for ADK 2.16 coordinator result…</p>
          )}
        </div>

        {result?.injection_finding.detected && (
          <div className="card card-compact notice-violet stack-sm">
            <h3 className="card-title">
              <ShieldAlert size={15} /> Prompt-Injection Quarantined (Pre-LLM)
            </h3>
            <div className="muted">
              Source: <strong>{result.injection_finding.source}</strong> · Patterns:{" "}
              <code>{result.injection_finding.matched_patterns.join(", ")}</code>
            </div>
            <div className="digest-box mono">{result.injection_finding.excerpt}</div>
          </div>
        )}

        {result && result.verdict.violations.length > 0 && (
          <div className="card card-compact stack-sm">
            <h3 className="card-title">
              <AlertTriangle size={15} /> Hard Constraint Violations ({result.verdict.violations.length})
            </h3>
            {result.verdict.violations.map((v, idx) => (
              <div key={`${v.code}-${idx}`} className="notice-box notice-error">
                <strong>{v.code}</strong> {v.regulation_citation && <span className="mono">{v.regulation_citation}</span>}
                <div>{v.message}</div>
              </div>
            ))}
          </div>
        )}

        <div className="card card-compact stack-sm">
          <div className="row-between">
            <h3 className="card-title">
              <Lock size={15} /> Two-Click SHA-256 Dispatch Publish
            </h3>
            {publishRecord && <span className="pill pill-ochre">{publishRecord.state}</span>}
          </div>

          {!result || !result.verdict.can_draft_dispatch ? (
            <div className="notice-box muted">
              Publish gate locked: <code>allow_constraint_violation=false</code> requires zero unresolved constraint violations and clean prompt-injection checks.
            </div>
          ) : (
            <div className="stack-sm">
              {publishError && <div className="notice-box notice-error">{publishError}</div>}

              {!publishRecord && (
                <>
                  <input
                    type="text"
                    className="input"
                    value={dispatcherId}
                    onChange={(e) => setDispatcherId(e.target.value)}
                    placeholder="Dispatcher ID"
                    aria-label="Dispatcher ID"
                  />
                  <input
                    type="text"
                    className="input"
                    value={publishNotes}
                    onChange={(e) => setPublishNotes(e.target.value)}
                    placeholder="Shift release notes (optional)"
                    aria-label="Shift release notes"
                  />
                  <button
                    type="button"
                    className="btn btn-primary btn-block"
                    disabled={publishBusy}
                    onClick={() => void handleDraft()}
                  >
                    <FileText size={14} /> Draft Dispatch Plan
                  </button>
                </>
              )}

              {publishRecord && (
                <>
                  <div className="digest-box mono">SHA-256: {publishRecord.payload_sha256}</div>

                  {publishRecord.state === "PLAN_DRAFTED" && (
                    <>
                      <input
                        type="text"
                        className="input"
                        value={approverId}
                        onChange={(e) => setApproverId(e.target.value)}
                        placeholder="Lead Approver ID"
                        aria-label="Lead Approver ID"
                      />
                      <button
                        type="button"
                        className="btn btn-primary btn-block"
                        disabled={publishBusy}
                        onClick={() => void handleApprove()}
                      >
                        <ShieldCheck size={14} /> Click 1: Approve Dispatch Plan
                      </button>
                    </>
                  )}

                  {publishRecord.state === "DISPATCHER_APPROVED" && (
                    <>
                      <input
                        type="url"
                        className="input"
                        value={webhookUrl}
                        onChange={(e) => setWebhookUrl(e.target.value)}
                        placeholder="Optional HTTPS webhook URL"
                        aria-label="Optional HTTPS webhook URL"
                      />
                      <button
                        type="button"
                        className="btn btn-sage btn-block"
                        disabled={publishBusy}
                        onClick={() => void handlePublish()}
                      >
                        <CheckCircle2 size={14} /> Click 2: Publish &amp; Generate Manifest
                      </button>
                    </>
                  )}

                  {publishRecord.state === "DISPATCH_PUBLISHED" && (
                    <div className="notice-box notice-success stack-sm">
                      <div>
                        Published <strong className="mono">{publishRecord.manifest_id}</strong> ({publishRecord.webhook_dispatch_status})
                      </div>
                      <a
                        className="btn btn-sage btn-block"
                        href={`/api/v1/dispatch/${encodeURIComponent(publishRecord.publish_id)}/manifest.pdf`}
                        download
                      >
                        <Download size={14} /> Download Driver Manifest PDF
                      </a>
                    </div>
                  )}
                </>
              )}
            </div>
          )}
        </div>

        <div className="card card-compact stack-sm">
          <h3 className="card-title">ADK 2.16 Execution Telemetry ({stages.length})</h3>
          {stages.length === 0 ? (
            <div className="muted">No stage events yet.</div>
          ) : (
            stages.map((st, idx) => (
              <div key={`${st.stage_id}-${idx}`} className="stage-item">
                <div>
                  <div className="stage-label">{st.label}</div>
                  <div className="stage-detail">{st.detail}</div>
                </div>
                <span className="mono muted">{st.duration_ms} ms</span>
              </div>
            ))
          )}
        </div>

        {result && result.maps_citations.length > 0 && (
          <div className="card card-compact stack-sm">
            <h3 className="card-title">
              <MapPin size={15} /> Grounded Google Maps Places ({result.maps_citations.length})
            </h3>
            <div className="row-wrap">
              {result.maps_citations.slice(0, 10).map((c, idx) => (
                <a
                  key={`${c.uri}-${idx}`}
                  href={c.uri}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="citation-chip"
                >
                  {c.title.slice(0, 32)} <ExternalLink size={10} />
                </a>
              ))}
            </div>
          </div>
        )}

        {result && result.retrieved_policies.length > 0 && (
          <div className="card card-compact stack-sm">
            <h3 className="card-title">Retrieved eCFR / SOP Clauses ({result.retrieved_policies.length})</h3>
            {result.retrieved_policies.map((p) => (
              <div key={p.chunk_id} className="unit-card">
                <strong className="mono">[{p.citation_code}]</strong>
                <div>{p.title}</div>
                <div className="muted">{p.content.slice(0, 150)}…</div>
              </div>
            ))}
          </div>
        )}
      </aside>
    </div>
  );
}
