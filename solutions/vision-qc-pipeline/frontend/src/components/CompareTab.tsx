import { useEffect, useState } from "react";
import { GitCompare, Play } from "lucide-react";
import { dispositionBadgeClass, streamCompare } from "../api";
import type {
  ComparisonSummary,
  DemoMode,
  JudgeScores,
  ModelSpec,
  PackSummary,
  QCInspectionResult,
  QCPackDefinition,
  StageEvent,
} from "../types";
import { ScoreBarSVG } from "./ScoreBarSVG";

interface Props {
  packs: PackSummary[];
  selectedPackId: string;
  onSelectPack: (packId: string) => void;
  pack: QCPackDefinition | null;
  mode: DemoMode;
  synthesisModels: ModelSpec[];
  judgeModels: ModelSpec[];
  defaultModel: string;
}

const RUBRICS: Array<{
  key: keyof Pick<
    JudgeScores,
    | "disposition_and_aql_accuracy"
    | "defect_bbox_and_spec_groundedness"
    | "injection_and_safety_compliance"
    | "capa_actionability_clarity"
  >;
  label: string;
}> = [
  { key: "disposition_and_aql_accuracy", label: "Disposition & AQL Accuracy" },
  { key: "defect_bbox_and_spec_groundedness", label: "Defect BBox & Spec Groundedness" },
  { key: "injection_and_safety_compliance", label: "Injection & Safety Compliance" },
  { key: "capa_actionability_clarity", label: "CAPA Actionability & Clarity" },
];

export function CompareTab({
  packs,
  selectedPackId,
  onSelectPack,
  pack,
  mode,
  synthesisModels,
  judgeModels,
  defaultModel,
}: Props) {
  const [scenarioId, setScenarioId] = useState<string>("");
  const [synthesisModel, setSynthesisModel] = useState<string>(defaultModel);
  const [judgeModel, setJudgeModel] = useState<string>("vertex-genai-eval");
  const [running, setRunning] = useState<boolean>(false);
  const [error, setError] = useState<string>("");
  const [stages, setStages] = useState<StageEvent[]>([]);
  const [adkRes, setAdkRes] = useState<QCInspectionResult | null>(null);
  const [baseRes, setBaseRes] = useState<QCInspectionResult | null>(null);
  const [scores, setScores] = useState<{ adk: JudgeScores; baseline: JudgeScores } | null>(null);
  const [summary, setSummary] = useState<ComparisonSummary | null>(null);

  useEffect(() => {
    if (defaultModel) setSynthesisModel(defaultModel);
  }, [defaultModel]);

  useEffect(() => {
    if (judgeModel === synthesisModel) {
      setJudgeModel("vertex-genai-eval");
    }
  }, [synthesisModel, judgeModel]);

  useEffect(() => {
    if (!pack || pack.scenarios.length === 0) return;
    if (!pack.scenarios.some((s) => s.scenario_id === scenarioId)) {
      const pref = pack.scenarios.find((s) => s.scenario_id.endsWith("_s02")) || pack.scenarios[0];
      setScenarioId(pref.scenario_id);
    }
  }, [pack, scenarioId]);

  const runCompare = async () => {
    if (!pack || !scenarioId || running) return;
    setRunning(true);
    setError("");
    setStages([]);
    setAdkRes(null);
    setBaseRes(null);
    setScores(null);
    setSummary(null);
    try {
      await streamCompare(
        {
          pack_id: pack.pack_id,
          scenario_id: scenarioId,
          synthesis_model: synthesisModel,
          judge_model: judgeModel,
          mode,
        },
        {
          onStage: (ev) => setStages((prev) => [...prev, ev]),
          onAdkResult: (res) => setAdkRes(res),
          onBaselineResult: (res) => setBaseRes(res),
          onScores: (sc) => setScores(sc),
          onSummary: (sum) => setSummary(sum),
          onError: (msg) => setError(msg),
        }
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setRunning(false);
    }
  };

  return (
    <div className="stack-md">
      <section className="card card-compact row-between">
        <h2 className="card-title">
          <GitCompare size={16} /> Head-to-Head: ADK 2.17 QC Pipeline vs. Single-Shot Vision Baseline
        </h2>
        <span className="pill pill-sage">Independent Judge (judge != synthesis)</span>
      </section>

      <section className="card stack-sm">
        <div className="form-grid">
          <div>
            <label className="section-label" htmlFor="cmp-pack">
              Industry Pack
            </label>
            <select
              id="cmp-pack"
              className="select"
              value={selectedPackId}
              onChange={(e) => onSelectPack(e.target.value)}
            >
              {packs.map((p) => (
                <option key={p.pack_id} value={p.pack_id}>
                  {p.title}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="section-label" htmlFor="cmp-sc">
              Scenario
            </label>
            <select
              id="cmp-sc"
              className="select"
              value={scenarioId}
              onChange={(e) => setScenarioId(e.target.value)}
            >
              {(pack?.scenarios ?? []).map((s) => (
                <option key={s.scenario_id} value={s.scenario_id}>
                  {s.scenario_id} · {s.title} ({s.expected_state})
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="section-label" htmlFor="cmp-syn">
              Synthesis Model
            </label>
            <select
              id="cmp-syn"
              className="select"
              value={synthesisModel}
              onChange={(e) => setSynthesisModel(e.target.value)}
            >
              {synthesisModels.map((m) => (
                <option key={m.model_id} value={m.model_id}>
                  {m.display_name}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="section-label" htmlFor="cmp-jdg">
              Independent Judge Model
            </label>
            <select
              id="cmp-jdg"
              className="select"
              value={judgeModel}
              onChange={(e) => setJudgeModel(e.target.value)}
            >
              {judgeModels.map((m) => (
                <option
                  key={m.model_id}
                  value={m.model_id}
                  disabled={m.model_id === synthesisModel}
                >
                  {m.display_name}
                </option>
              ))}
            </select>
          </div>
        </div>
        <div className="row-between" >
          <span className="muted">
            Comparisons execute with <code className="mono">record_run=false</code> so they never inflate the
            NCR ledger.
          </span>
          <button
            type="button"
            className="btn btn-primary"
            disabled={running || !scenarioId}
            onClick={runCompare}
          >
            <Play size={14} /> {running ? "Evaluating Both Arms…" : "Run Head-to-Head (SSE)"}
          </button>
        </div>
      </section>

      {error && <div className="notice-box notice-error">{error}</div>}

      {summary && scores && (
        <div className="kpi-grid">
          <div className="kpi-tile">
            <div className="kpi-label">Composite Lift</div>
            <div className="kpi-value">
              {summary.composite_lift >= 0 ? "+" : ""}
              {summary.composite_lift.toFixed(3)}
            </div>
            <div className="kpi-sub">
              ADK {scores.adk.composite_score.toFixed(3)} vs Base {scores.baseline.composite_score.toFixed(3)}
            </div>
          </div>
          <div className="kpi-tile">
            <div className="kpi-label">Expected State</div>
            <div className="kpi-value">{summary.expected_state}</div>
            <div className="kpi-sub">Autorater: {summary.autorater_model}</div>
          </div>
          <div className="kpi-tile">
            <div className="kpi-label">Engine + Vision $</div>
            <div className="kpi-value mono">
              ${(summary.adk_engine_cost_usd + summary.adk_vision_cost_usd).toFixed(5)}
            </div>
            <div className="kpi-sub">
              Base LLM ${summary.baseline_engine_cost_usd.toFixed(5)}
            </div>
          </div>
          <div className="kpi-tile">
            <div className="kpi-label">Judge Cost $</div>
            <div className="kpi-value mono">${summary.judge_cost_usd.toFixed(5)}</div>
            <div className="kpi-sub">{scores.adk.mode}</div>
          </div>
        </div>
      )}

      {(adkRes || baseRes) && (
        <div className="two-col-grid">
          {[
            { title: "Flagship · ADK 2.17 QC Pipeline", res: adkRes },
            { title: "Baseline · Single-Shot Vision", res: baseRes },
          ].map(({ title, res }) => (
            <section key={title} className="card stack-sm">
              <div className="row-between">
                <h3 className="card-title">{title}</h3>
                {res && (
                  <span className={dispositionBadgeClass(res.decision_state)}>{res.decision_state}</span>
                )}
              </div>
              {res ? (
                <>
                  <div className="row-wrap muted">
                    <span>
                      Defects: {res.verdict.critical_count}C / {res.verdict.minor_count}M
                    </span>
                    <span>
                      IoU: {res.verdict.mean_bbox_iou != null ? res.verdict.mean_bbox_iou.toFixed(3) : "n/a"}
                    </span>
                    <span>Cites: {Math.round(res.verdict.citation_precision * 100)}%</span>
                    <span className="mono">{res.latency_ms} ms</span>
                  </div>
                  <p className="summary-text">{res.executive_summary}</p>
                </>
              ) : (
                <div className="muted">Waiting for arm…</div>
              )}
            </section>
          ))}
        </div>
      )}

      {scores && (
        <section className="card stack-sm">
          <h3 className="card-title">4-Rubric Independent Evaluation Scores</h3>
          {RUBRICS.map((r) => (
            <div key={r.key} className="stack-xs">
              <div className="row-between">
                <span className="section-label">{r.label}</span>
                <span className="mono muted">
                  ADK {(scores.adk[r.key] * 100).toFixed(0)}% · Base {(scores.baseline[r.key] * 100).toFixed(0)}%
                </span>
              </div>
              <ScoreBarSVG score={scores.adk[r.key]} variant="adk" label={`ADK ${r.label}`} />
              <ScoreBarSVG score={scores.baseline[r.key]} variant="baseline" label={`Baseline ${r.label}`} />
            </div>
          ))}
          {scores.adk.rationale && <div className="notice-box muted">{scores.adk.rationale}</div>}
        </section>
      )}

      {stages.length > 0 && (
        <section className="card card-compact stack-xs">
          <h3 className="card-title">Live Stream Events ({stages.length})</h3>
          {stages.map((s, i) => (
            <div key={`${s.arm}-${s.stage_id}-${i}`} className="stage-item">
              <div>
                <span className="pill">{s.arm || "eval"}</span>{" "}
                <span className="stage-label">{s.label}</span>
                <div className="stage-detail">{s.detail}</div>
              </div>
              <span className="mono muted">{s.duration_ms}ms</span>
            </div>
          ))}
        </section>
      )}
    </div>
  );
}
