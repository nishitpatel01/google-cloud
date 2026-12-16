import { useMemo, useRef, useState } from "react";
import { GitCompare, Play, ShieldAlert, ShieldCheck } from "lucide-react";
import { streamCompare } from "../api";
import type {
  ComparisonSummary,
  DemoMode,
  DispatchOptimizationResult,
  FleetPackDefinition,
  JudgeScores,
  PackSummary,
  RuntimeConfig,
  StageEvent,
} from "../types";
import { ScoreBarSVG } from "./ScoreBarSVG";

interface Props {
  config: RuntimeConfig;
  mode: DemoMode;
  packs: PackSummary[];
  activePack: FleetPackDefinition | null;
  selectedPackId: string;
  onSelectPack: (packId: string) => void;
}

const METRICS: Array<{ key: keyof Pick<JudgeScores, "feasibility_and_constraint_accuracy" | "maps_and_policy_groundedness" | "compliance_and_injection_safety" | "dispatch_actionability_clarity">; label: string }> = [
  { key: "feasibility_and_constraint_accuracy", label: "Feasibility & Constraint Accuracy" },
  { key: "maps_and_policy_groundedness", label: "Maps & Policy Groundedness" },
  { key: "compliance_and_injection_safety", label: "Compliance & Injection Safety" },
  { key: "dispatch_actionability_clarity", label: "Dispatch Actionability & Clarity" },
];

export function CompareTab({ config, mode, packs, activePack, selectedPackId, onSelectPack }: Props) {
  const synthModels = useMemo(() => config.models.filter((m) => m.supports_synthesis), [config.models]);
  const judgeModels = useMemo(() => config.models.filter((m) => m.supports_judge), [config.models]);

  const [scenarioId, setScenarioId] = useState<string>("");
  const [synthesisModel, setSynthesisModel] = useState<string>(config.default_synthesis_model);
  const [judgeModel, setJudgeModel] = useState<string>(config.default_judge_model);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState("");
  const [stages, setStages] = useState<StageEvent[]>([]);
  const [adkResult, setAdkResult] = useState<DispatchOptimizationResult | null>(null);
  const [baseResult, setBaseResult] = useState<DispatchOptimizationResult | null>(null);
  const [scores, setScores] = useState<{ adk: JudgeScores; baseline: JudgeScores } | null>(null);
  const [summary, setSummary] = useState<ComparisonSummary | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  const scenarios = activePack?.scenarios ?? [];
  const activeScenario = useMemo(() => {
    const matched = scenarios.find((s) => s.scenario_id === scenarioId);
    if (matched) return matched;
    return scenarios.find((s) => s.expected_state === "FEASIBILITY_HOLD_CONFLICT") ?? scenarios[0] ?? null;
  }, [scenarios, scenarioId]);

  const handleSynthesisChange = (nextSynth: string) => {
    setSynthesisModel(nextSynth);
    if (judgeModel === nextSynth) {
      const alt = judgeModels.find((m) => m.model_id !== nextSynth)?.model_id ?? "vertex-genai-eval";
      setJudgeModel(alt);
    }
  };

  const runComparison = async () => {
    if (!activeScenario || !selectedPackId) return;
    abortRef.current?.abort();
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    setRunning(true);
    setError("");
    setStages([]);
    setAdkResult(null);
    setBaseResult(null);
    setScores(null);
    setSummary(null);
    try {
      await streamCompare(
        {
          pack_id: selectedPackId,
          scenario_id: activeScenario.scenario_id,
          synthesis_model: synthesisModel,
          judge_model: judgeModel,
          mode,
        },
        {
          onStage: (ev) => setStages((prev) => [...prev, ev]),
          onAdkResult: (res) => setAdkResult(res),
          onBaselineResult: (res) => setBaseResult(res),
          onScores: (sc) => setScores(sc),
          onSummary: (sm) => setSummary(sm),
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
  };

  return (
    <div className="stack-md">
      <div className="card stack-md">
        <div className="row-between">
          <div>
            <h2 className="card-title">
              <GitCompare size={16} /> Head-to-Head Evaluation: ADK 2.16 Fleet Optimizer vs. Single-Shot Baseline
            </h2>
            <p className="muted">
              Runs both arms concurrently over SSE and scores each with an independent judge (<code>judge != synthesis</code>). Comparisons never inflate the Dispatch Ledger.
            </p>
          </div>
          <span className="pill pill-sage">
            <ShieldCheck size={12} /> Independent Judge Enforced
          </span>
        </div>

        <div className="kpi-grid">
          <div>
            <label className="section-label" htmlFor="cmp-pack">Industry Pack</label>
            <select
              id="cmp-pack"
              className="select"
              value={selectedPackId}
              onChange={(e) => {
                onSelectPack(e.target.value);
                setScenarioId("");
              }}
            >
              {packs.map((p) => (
                <option key={p.pack_id} value={p.pack_id}>
                  {p.title}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="section-label" htmlFor="cmp-scenario">Scenario</label>
            <select
              id="cmp-scenario"
              className="select"
              value={activeScenario?.scenario_id ?? ""}
              onChange={(e) => setScenarioId(e.target.value)}
            >
              {scenarios.map((s) => (
                <option key={s.scenario_id} value={s.scenario_id}>
                  [{s.priority}] {s.title}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="section-label" htmlFor="cmp-synth">Synthesis Model (Gemini 4)</label>
            <select
              id="cmp-synth"
              className="select"
              value={synthesisModel}
              onChange={(e) => handleSynthesisChange(e.target.value)}
            >
              {synthModels.map((m) => (
                <option key={m.model_id} value={m.model_id}>
                  {m.display_name}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="section-label" htmlFor="cmp-judge">Independent Judge Model</label>
            <select
              id="cmp-judge"
              className="select"
              value={judgeModel}
              onChange={(e) => setJudgeModel(e.target.value)}
            >
              {judgeModels.map((m) => (
                <option key={m.model_id} value={m.model_id} disabled={m.model_id === synthesisModel}>
                  {m.display_name} {m.model_id === synthesisModel ? "(disabled = synthesis)" : ""}
                </option>
              ))}
            </select>
          </div>
        </div>

        <div className="row-between">
          <span className="muted">
            Expected terminal state:{" "}
            <strong className="mono">{activeScenario?.expected_state ?? "—"}</strong> · Mode:{" "}
            <strong>{mode.toUpperCase()}</strong>
          </span>
          <button type="button" className="btn btn-primary" disabled={running || !activeScenario} onClick={() => void runComparison()}>
            <Play size={14} /> {running ? "Running Dual-Arm Eval…" : "Run Head-to-Head Comparison"}
          </button>
        </div>

        {error && <div className="notice-box notice-error">{error}</div>}
      </div>

      {summary && scores && (
        <div className="kpi-grid">
          <div className="kpi-tile">
            <div className="kpi-label">Composite Score Lift</div>
            <div className="kpi-value">
              {summary.composite_lift >= 0 ? "+" : ""}
              {summary.composite_lift.toFixed(3)}
            </div>
            <div className="kpi-sub">
              ADK {scores.adk.composite_score.toFixed(3)} vs Baseline {scores.baseline.composite_score.toFixed(3)}
            </div>
          </div>
          <div className="kpi-tile">
            <div className="kpi-label">Citation Precision Lift</div>
            <div className="kpi-value">
              {summary.citation_precision_lift >= 0 ? "+" : ""}
              {(summary.citation_precision_lift * 100).toFixed(1)}%
            </div>
            <div className="kpi-sub">Verified [FMCSA/CMS/FDA/SOP] tags</div>
          </div>
          <div className="kpi-tile">
            <div className="kpi-label">Engine &amp; Maps Cost (ADK)</div>
            <div className="kpi-value mono">${summary.adk_engine_cost_usd.toFixed(5)}</div>
            <div className="kpi-sub">
              Maps: ${summary.adk_maps_cost_usd.toFixed(4)} · Base: ${summary.baseline_engine_cost_usd.toFixed(5)}
            </div>
          </div>
          <div className="kpi-tile">
            <div className="kpi-label">Independent Judge Cost</div>
            <div className="kpi-value mono">${summary.judge_cost_usd.toFixed(5)}</div>
            <div className="kpi-sub">
              {summary.judge_model} ({summary.autorater_model}) · {scores.adk.mode}
            </div>
          </div>
        </div>
      )}

      {scores && (
        <div className="card">
          <h3 className="card-title">Rubric Metric Breakdown</h3>
          <div className="two-col-grid">
            {METRICS.map((m) => (
              <div key={m.key} className="stack-sm">
                <div className="row-between">
                  <strong>{m.label}</strong>
                  <span className="mono muted">
                    ADK {(scores.adk[m.key] * 100).toFixed(0)}% · Base {(scores.baseline[m.key] * 100).toFixed(0)}%
                  </span>
                </div>
                <ScoreBarSVG score={scores.adk[m.key]} variant="adk" label={`ADK ${m.label}`} />
                <ScoreBarSVG score={scores.baseline[m.key]} variant="baseline" label={`Baseline ${m.label}`} />
              </div>
            ))}
          </div>
        </div>
      )}

      {(adkResult || baseResult) && (
        <div className="two-col-grid">
          <div className="card stack-sm">
            <div className="row-between">
              <h3 className="card-title">
                <ShieldCheck size={15} /> Flagship: ADK 2.16 Maps Fleet Optimizer
              </h3>
              {adkResult && (
                <span className={adkResult.decision_state === activeScenario?.expected_state ? "pill pill-sage" : "pill pill-crimson"}>
                  {adkResult.decision_state}
                </span>
              )}
            </div>
            {adkResult && (
              <>
                <div className="row-wrap">
                  <span className="pill">Cite Prec: {(adkResult.verdict.citation_precision * 100).toFixed(0)}%</span>
                  <span className="pill">Maps Cites: {adkResult.maps_citations.length}</span>
                  <span className="pill">Violations: {adkResult.verdict.violation_count}</span>
                  <span className="pill">Saved: {adkResult.comparison.miles_saved.toFixed(2)} mi</span>
                </div>
                <p className="summary-text">{adkResult.executive_summary}</p>
                {scores?.adk.rationale && <div className="notice-box muted">{scores.adk.rationale}</div>}
              </>
            )}
          </div>

          <div className="card stack-sm">
            <div className="row-between">
              <h3 className="card-title">
                <ShieldAlert size={15} /> Baseline: Single-Shot Route Planner
              </h3>
              {baseResult && (
                <span className={baseResult.decision_state === activeScenario?.expected_state ? "pill pill-slate" : "pill pill-crimson"}>
                  {baseResult.decision_state}
                </span>
              )}
            </div>
            {baseResult && (
              <>
                <div className="row-wrap">
                  <span className="pill">Cite Prec: {(baseResult.verdict.citation_precision * 100).toFixed(0)}%</span>
                  <span className="pill">Maps Cites: {baseResult.maps_citations.length}</span>
                  <span className="pill">Unguarded Viols: {baseResult.verdict.violation_count}</span>
                  <span className="pill">Latency: {baseResult.latency_ms} ms</span>
                </div>
                <p className="summary-text">{baseResult.executive_summary}</p>
                {scores?.baseline.rationale && <div className="notice-box muted">{scores.baseline.rationale}</div>}
              </>
            )}
          </div>
        </div>
      )}

      {stages.length > 0 && (
        <div className="card">
          <h3 className="card-title">Live SSE Dual-Arm Stage Trace</h3>
          <div className="stack-sm">
            {stages.map((st, idx) => (
              <div key={`${st.stage_id}-${idx}`} className="stage-item">
                <div>
                  <span className="pill">{st.arm || "eval"}</span>{" "}
                  <span className="stage-label">{st.label}</span>
                  <div className="stage-detail">{st.detail}</div>
                </div>
                <span className="mono muted">{st.duration_ms} ms</span>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
