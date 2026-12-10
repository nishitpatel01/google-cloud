import { useState } from "react";
import { GitCompare, Play, ShieldCheck } from "lucide-react";
import { streamCompare } from "../api";
import type {
  CompareCompletePayload,
  ExecutionMode,
  ModelSpec,
  PackSummary,
  StageEvent,
} from "../types";

interface Props {
  packs: PackSummary[];
  selectedPackId: string;
  selectedCaseId: string;
  mode: ExecutionMode;
  models: ModelSpec[];
  synthesisModel: string;
  onSelectSynthesisModel: (modelId: string) => void;
}

export function CompareTab({
  packs,
  selectedPackId,
  selectedCaseId,
  mode,
  models,
  synthesisModel,
  onSelectSynthesisModel,
}: Props) {
  const activePack = packs.find((p) => p.pack_id === selectedPackId) ?? packs[0];
  const [caseId, setCaseId] = useState(selectedCaseId || activePack?.cases[0]?.case_id || "");
  const [judgeModel, setJudgeModel] = useState("vertex-genai-eval");
  const [running, setRunning] = useState(false);
  const [error, setError] = useState("");
  const [stages, setStages] = useState<StageEvent[]>([]);
  const [comparison, setComparison] = useState<CompareCompletePayload | null>(null);

  const synthModels = models.filter((m) => m.supports_synthesis);
  const judgeModels = models.filter((m) => m.supports_judge);
  const effectiveCaseId =
    activePack?.cases.some((c) => c.case_id === caseId)
      ? caseId
      : activePack?.cases[0]?.case_id || "";

  async function handleRunCompare() {
    if (!activePack || !effectiveCaseId) return;
    setRunning(true);
    setError("");
    setStages([]);
    try {
      const payload = await streamCompare(
        {
          pack_id: activePack.pack_id,
          case_id: effectiveCaseId,
          synthesis_model: synthesisModel,
          judge_model: judgeModel,
          mode,
        },
        (ev) => setStages((prev) => [...prev, ev])
      );
      setComparison(payload);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Comparison failed");
    } finally {
      setRunning(false);
    }
  }

  return (
    <div>
      <div className="card">
        <div className="card-header">
          <h2 className="card-title">
            <GitCompare size={16} /> Head-to-Head Evaluation: ADK 2.16 Multimodal Adjudicator vs. Single-Shot Baseline
          </h2>
          <span className="badge badge-sage">
            <ShieldCheck size={12} /> Independent Judge (judge ≠ synthesis)
          </span>
        </div>

        <div className="kpi-strip">
          <div>
            <label className="field-label" htmlFor="cmp-case">
              Packet Case ({activePack?.title})
            </label>
            <select
              id="cmp-case"
              className="select"
              value={effectiveCaseId}
              onChange={(e) => setCaseId(e.target.value)}
            >
              {(activePack?.cases ?? []).map((c) => (
                <option key={c.case_id} value={c.case_id}>
                  {c.title}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="field-label" htmlFor="cmp-synth">
              Synthesis Model
            </label>
            <select
              id="cmp-synth"
              className="select"
              value={synthesisModel}
              onChange={(e) => {
                const next = e.target.value;
                onSelectSynthesisModel(next);
                if (judgeModel === next) setJudgeModel("vertex-genai-eval");
              }}
            >
              {synthModels.map((m) => (
                <option key={m.model_id} value={m.model_id}>
                  {m.display_name}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="field-label" htmlFor="cmp-judge">
              Independent Judge Model
            </label>
            <select
              id="cmp-judge"
              className="select"
              value={judgeModel}
              onChange={(e) => setJudgeModel(e.target.value)}
            >
              {judgeModels.map((m) => (
                <option key={m.model_id} value={m.model_id} disabled={m.model_id === synthesisModel}>
                  {m.display_name}
                  {m.model_id === synthesisModel ? " (Disabled: equals synthesis)" : ""}
                </option>
              ))}
            </select>
          </div>
          <div className="action-row">
            <button
              type="button"
              className="btn btn-primary btn-full"
              disabled={running}
              onClick={() => void handleRunCompare()}
            >
              <Play size={15} /> {running ? "Evaluating Both Engines..." : "Run Head-to-Head Duel"}
            </button>
          </div>
        </div>

        {error && <div className="error-banner">{error}</div>}
      </div>

      {comparison && (
        <div className="two-col">
          {[
            {
              title: "Flagship: Google ADK 2.16 Multimodal Adjudicator",
              badge: "DocAI + Vision + BQ Hybrid + Python Gate",
              res: comparison.adk_result,
            },
            {
              title: "Baseline: Single-Shot Flat-Text Prompt",
              badge: "No Vision · No Hidden-PDF Guard · No Policy Gate",
              res: comparison.baseline_result,
            },
          ].map((arm) => (
            <div key={arm.res.engine_id} className="card">
              <div className="card-header">
                <h3 className="card-title">{arm.title}</h3>
                <span className="badge badge-slate">{arm.badge}</span>
              </div>
              <div className="kpi-strip">
                <div className="kpi-tile">
                  <div className="kpi-label">Decision</div>
                  <div className="kpi-value">{arm.res.decision_state === comparison.expected_state ? "MATCH" : "MISS"}</div>
                  <div className="muted">{arm.res.decision_state}</div>
                </div>
                <div className="kpi-tile">
                  <div className="kpi-label">Composite</div>
                  <div className="kpi-value">
                    {arm.res.judge_scores ? arm.res.judge_scores.composite_score.toFixed(3) : "—"}
                  </div>
                  <div className="muted">{arm.res.judge_scores?.judge_model}</div>
                </div>
                <div className="kpi-tile">
                  <div className="kpi-label">BBoxes / Cites</div>
                  <div className="kpi-value">{arm.res.bboxes.length}</div>
                  <div className="muted">
                    [POL] {(arm.res.policy_gate.citation_precision * 100).toFixed(0)}%
                  </div>
                </div>
                <div className="kpi-tile">
                  <div className="kpi-label">Engine / Judge $</div>
                  <div className="kpi-value">${arm.res.engine_cost_usd.toFixed(4)}</div>
                  <div className="muted">
                    Judge ${(arm.res.judge_scores?.judge_cost_usd ?? 0).toFixed(4)}
                  </div>
                </div>
              </div>
              <p>
                <strong>Summary:</strong> {arm.res.executive_summary}
              </p>
              {arm.res.judge_scores?.rationale && (
                <div className="bbox-inspector">
                  <strong>Judge Audit Verdict:</strong> {arm.res.judge_scores.rationale}
                </div>
              )}
            </div>
          ))}
        </div>
      )}

      {stages.length > 0 && (
        <div className="card">
          <h3 className="card-title">Comparison Telemetry Trace ({stages.length} events)</h3>
          <div className="stage-timeline">
            {stages.slice(-8).map((s, idx) => (
              <div key={`${s.stage_id}-${idx}`} className="stage-row">
                <span>
                  [{s.arm || "eval"}] <strong>{s.label}</strong> — {s.detail}
                </span>
                <span className="badge badge-slate">{s.duration_ms}ms</span>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
