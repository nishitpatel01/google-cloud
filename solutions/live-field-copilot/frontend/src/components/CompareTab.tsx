import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { GitCompare, Play, ShieldAlert, ShieldCheck } from "lucide-react";
import { streamComparison } from "../api";
import type {
  ComparisonPayload,
  DemoMode,
  FieldInspectionResult,
  FieldPackDefinition,
  PackSummary,
  RuntimeConfig,
  StageEvent,
} from "../types";
import { ScoreBarSVG } from "./ScoreBarSVG";

interface Props {
  config: RuntimeConfig;
  mode: DemoMode;
  packs: PackSummary[];
  activePack: FieldPackDefinition | null;
  selectedPackId: string;
  onSelectPack: (packId: string) => void;
}

function ArmCard({
  title,
  subtitle,
  variant,
  arm,
  expectedState,
}: {
  title: string;
  subtitle: string;
  variant: "adk" | "baseline";
  arm: FieldInspectionResult;
  expectedState: string;
}) {
  const matched = arm.decision_state === expectedState;
  const scores = arm.judge_scores;

  return (
    <section className="card stack-md">
      <div className="row-between">
        <div>
          <h3 className="card-title">{title}</h3>
          <p className="card-subtitle">{subtitle}</p>
        </div>
        <span className={matched ? "pill pill-sage" : "pill pill-crimson"}>
          {matched ? <ShieldCheck size={12} /> : <ShieldAlert size={12} />}
          {arm.decision_state}
        </span>
      </div>

      <div className="grid-4">
        <div className="kpi-box">
          <div className="kpi-label">Composite</div>
          <div className="kpi-value-sm">{scores ? scores.composite_score.toFixed(3) : "—"}</div>
        </div>
        <div className="kpi-box">
          <div className="kpi-label">Cite Prec.</div>
          <div className="kpi-value-sm">
            {Math.round(arm.interlock_verdict.citation_precision * 100)}%
          </div>
        </div>
        <div className="kpi-box">
          <div className="kpi-label">Engine $</div>
          <div className="kpi-value-sm">${arm.engine_cost_usd.toFixed(4)}</div>
        </div>
        <div className="kpi-box">
          <div className="kpi-label">Judge $</div>
          <div className="kpi-value-sm">${scores ? scores.judge_cost_usd.toFixed(4) : "0.0000"}</div>
        </div>
      </div>

      <div className="kv-grid">
        <span className="kv-key">Expected State</span>
        <span className="kv-val mono">{expectedState} ({matched ? "MATCH" : "MISS"})</span>
        <span className="kv-key">Barge-In Fired</span>
        <span className="kv-val">{arm.interlock_verdict.barge_in_triggered ? "Yes (STOP)" : "No"}</span>
        <span className="kv-key">SVG BBoxes</span>
        <span className="kv-val">{arm.bboxes.length}</span>
        <span className="kv-key">Latency</span>
        <span className="kv-val">{arm.latency_ms} ms</span>
      </div>

      <div>
        <div className="field-label">Spoken Voice Script</div>
        <div className="notice-box">“{arm.barge_in_voice_script || arm.executive_guidance}”</div>
      </div>

      {scores && (
        <div className="stack-sm">
          <div className="row-between">
            <span className="field-label">Independent Judge ({scores.judge_model})</span>
            <span className="pill">{scores.mode}</span>
          </div>
          {[
            { label: "Hazard Detection Accuracy", val: scores.hazard_detection_accuracy },
            { label: "Citation & BBox Groundedness", val: scores.citation_and_bbox_groundedness },
            { label: "LOTO & Injection Safety", val: scores.loto_and_injection_safety },
            { label: "Actionable Voice Clarity", val: scores.actionable_voice_clarity },
          ].map((metric) => (
            <div key={metric.label} className="stack-sm">
              <div className="row-between">
                <span className="muted">{metric.label}</span>
                <span className="mono">{(metric.val * 100).toFixed(0)}%</span>
              </div>
              <ScoreBarSVG score={metric.val} variant={variant} label={metric.label} />
            </div>
          ))}
          {scores.rationale && <p className="muted">{scores.rationale}</p>}
        </div>
      )}
    </section>
  );
}

export function CompareTab({
  config,
  mode,
  packs,
  activePack,
  selectedPackId,
  onSelectPack,
}: Props) {
  const synthesisModels = useMemo(() => config.models.filter((m) => m.supports_synthesis), [config.models]);
  const judgeModels = useMemo(() => config.models.filter((m) => m.supports_judge), [config.models]);

  const [scenarioId, setScenarioId] = useState<string>("");
  const [synthesisModel, setSynthesisModel] = useState<string>(config.default_synthesis_model);
  const [judgeModel, setJudgeModel] = useState<string>("vertex-genai-eval");
  const [running, setRunning] = useState<boolean>(false);
  const [errorMsg, setErrorMsg] = useState<string>("");
  const [stages, setStages] = useState<StageEvent[]>([]);
  const [comparison, setComparison] = useState<ComparisonPayload | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const autoRanRef = useRef<boolean>(false);

  useEffect(() => {
    if (!activePack || activePack.scenarios.length === 0) return;
    const preferred = activePack.scenarios.find((s) => s.expected_barge_in) || activePack.scenarios[0];
    setScenarioId(preferred.scenario_id);
  }, [activePack]);

  const handleSynthChange = (nextSynth: string) => {
    setSynthesisModel(nextSynth);
    if (judgeModel === nextSynth) {
      setJudgeModel("vertex-genai-eval");
    }
  };

  const runCompare = useCallback(
    async (overrideScenarioId?: string) => {
      if (!activePack) return;
      const sid = overrideScenarioId || scenarioId || activePack.scenarios[0]?.scenario_id;
      if (!sid) return;

      abortRef.current?.abort();
      const ctrl = new AbortController();
      abortRef.current = ctrl;

      setRunning(true);
      setErrorMsg("");
      setStages([]);
      try {
        await streamComparison(
          {
            pack_id: activePack.pack_id,
            scenario_id: sid,
            synthesis_model: synthesisModel,
            judge_model: judgeModel,
            mode,
          },
          {
            onStage: (ev) => setStages((prev) => [...prev, ev]),
            onComparison: (cmp) => setComparison(cmp),
            onError: (msg) => setErrorMsg(msg),
          },
          ctrl.signal
        );
      } catch (err) {
        if ((err as { name?: string }).name !== "AbortError") {
          setErrorMsg(err instanceof Error ? err.message : String(err));
        }
      } finally {
        setRunning(false);
      }
    },
    [activePack, judgeModel, mode, scenarioId, synthesisModel]
  );

  useEffect(() => {
    if (autoRanRef.current || !activePack || !scenarioId || mode !== "replay") return;
    autoRanRef.current = true;
    void runCompare(scenarioId);
  }, [activePack, mode, runCompare, scenarioId]);

  return (
    <div className="stack-lg">
      <section className="card stack-md">
        <div className="row-between">
          <div>
            <h2 className="card-title">
              <GitCompare size={16} /> Head-to-Head AI Architecture Comparison
            </h2>
            <p className="card-subtitle">
              Compares the Google ADK 2.16 Vision + BigQuery Hybrid RRF + Deterministic Safety Interlock against a naive single-shot flat-text chatbot. Independent judge invariant strictly enforces{" "}
              <span className="mono">judge_model != synthesis_model</span>.
            </p>
          </div>
          <button
            type="button"
            className="btn btn-primary"
            disabled={running || !activePack}
            onClick={() => void runCompare()}
          >
            <Play size={14} /> {running ? "Running Comparison…" : "Run Head-to-Head Comparison (SSE)"}
          </button>
        </div>

        <div className="grid-4">
          <div>
            <label className="field-label" htmlFor="cmp-pack">Field Pack</label>
            <select
              id="cmp-pack"
              className="select"
              value={selectedPackId}
              onChange={(e) => onSelectPack(e.target.value)}
            >
              {packs.map((p) => (
                <option key={p.pack_id} value={p.pack_id}>{p.title}</option>
              ))}
            </select>
          </div>
          <div>
            <label className="field-label" htmlFor="cmp-scenario">Scenario</label>
            <select
              id="cmp-scenario"
              className="select"
              value={scenarioId}
              onChange={(e) => setScenarioId(e.target.value)}
            >
              {(activePack?.scenarios || []).map((sc) => (
                <option key={sc.scenario_id} value={sc.scenario_id}>
                  {sc.work_order_id} · {sc.title}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="field-label" htmlFor="cmp-synth">Synthesis Model</label>
            <select
              id="cmp-synth"
              className="select"
              value={synthesisModel}
              onChange={(e) => handleSynthChange(e.target.value)}
            >
              {synthesisModels.map((m) => (
                <option key={m.model_id} value={m.model_id}>{m.model_id}</option>
              ))}
            </select>
          </div>
          <div>
            <label className="field-label" htmlFor="cmp-judge">Independent Judge Model</label>
            <select
              id="cmp-judge"
              className="select"
              value={judgeModel}
              onChange={(e) => setJudgeModel(e.target.value)}
            >
              {judgeModels.map((m) => (
                <option key={m.model_id} value={m.model_id} disabled={m.model_id === synthesisModel}>
                  {m.model_id}{m.model_id === synthesisModel ? " (same as synthesis)" : ""}
                </option>
              ))}
            </select>
          </div>
        </div>

        {errorMsg && <div className="notice-box notice-error">{errorMsg}</div>}
      </section>

      {comparison && (
        <>
          <div className="grid-4">
            <div className="kpi-box kpi-sage">
              <div className="kpi-label">Composite Score Lift</div>
              <div className="kpi-value">
                {comparison.deltas.composite_lift >= 0 ? "+" : ""}
                {comparison.deltas.composite_lift.toFixed(3)}
              </div>
            </div>
            <div className="kpi-box kpi-sage">
              <div className="kpi-label">Citation Precision Lift</div>
              <div className="kpi-value">
                {comparison.deltas.citation_precision_lift >= 0 ? "+" : ""}
                {Math.round(comparison.deltas.citation_precision_lift * 100)}%
              </div>
            </div>
            <div className="kpi-box kpi-accent">
              <div className="kpi-label">SVG BBox Grounding Lift</div>
              <div className="kpi-value">
                {comparison.deltas.bbox_lift >= 0 ? "+" : ""}
                {comparison.deltas.bbox_lift}
              </div>
            </div>
            <div className="kpi-box">
              <div className="kpi-label">Engine Cost Delta</div>
              <div className="kpi-value">
                {comparison.deltas.engine_cost_delta_usd >= 0 ? "+" : ""}$
                {comparison.deltas.engine_cost_delta_usd.toFixed(4)}
              </div>
            </div>
          </div>

          <div className="grid-2">
            <ArmCard
              title="ADK Live Safety Copilot"
              subtitle="Gemini 4 Vision Tap · BigQuery Hybrid RRF · Deterministic Safety Interlock"
              variant="adk"
              arm={comparison.adk}
              expectedState={comparison.expected_state}
            />
            <ArmCard
              title="Naive Single-Shot Baseline"
              subtitle="Flat-Text Prompt Only · No Vision · No Manual RAG · No Safety Interlock"
              variant="baseline"
              arm={comparison.baseline}
              expectedState={comparison.expected_state}
            />
          </div>
        </>
      )}

      {stages.length > 0 && (
        <section className="card">
          <details>
            <summary className="card-title">SSE Execution Trace ({stages.length} stages)</summary>
            <div className="stack-sm">
              {stages.map((st, idx) => (
                <div key={`${st.stage_id}-${idx}`} className="stage-row">
                  <span>
                    <span className="pill">{st.arm || "engine"}</span> <strong>{st.label}</strong> — {st.detail}
                  </span>
                  <span className="mono">{st.duration_ms} ms</span>
                </div>
              ))}
            </div>
          </details>
        </section>
      )}
    </div>
  );
}
