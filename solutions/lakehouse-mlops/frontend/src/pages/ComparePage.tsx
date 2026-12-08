import { GitCompareArrows, Play } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { streamComparison } from "../api/client";
import { DataChart } from "../components/DataChart";
import { SQLInspector } from "../components/SQLInspector";
import type {
  AnalysisResult,
  ExecutionMode,
  MetaResponse,
  PackSummary,
} from "../types/lakehouse";
import { formatDurationMs, formatPercent, formatUsd } from "../utils/format";

interface ComparePageProps {
  meta: MetaResponse | null;
  pack: PackSummary | null;
  mode: ExecutionMode;
  synthesisModel: string;
  onRunningChange: (running: boolean) => void;
}

export function ComparePage({
  meta,
  pack,
  mode,
  synthesisModel,
  onRunningChange,
}: ComparePageProps) {
  const [questionId, setQuestionId] = useState<string>("");
  const [judgeModel, setJudgeModel] = useState<string>("vertex-genai-eval");
  const [running, setRunning] = useState<boolean>(false);
  const [baseline, setBaseline] = useState<AnalysisResult | null>(null);
  const [loopRes, setLoopRes] = useState<AnalysisResult | null>(null);
  const [error, setError] = useState<string>("");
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

  useEffect(() => {
    if (pack && pack.questions.length > 0) {
      // Default to fan-out trap question when available to showcase LoopAgent self-correction
      const trap = pack.questions.find((q) => q.fanout_trap) ?? pack.questions[0];
      setQuestionId(trap.question_id);
      setBaseline(null);
      setLoopRes(null);
      setError("");
    }
  }, [pack]);

  const handleRunCompare = async () => {
    if (!pack || !questionId) return;
    abortRef.current?.abort();
    const ctrl = new AbortController();
    abortRef.current = ctrl;

    setRunning(true);
    onRunningChange(true);
    setBaseline(null);
    setLoopRes(null);
    setError("");

    try {
      await streamComparison(
        {
          pack_id: pack.pack_id,
          question_id: questionId,
          synthesis_model: synthesisModel,
          judge_model: judgeModel || null,
          mode,
        },
        {
          onComparison: (cmp) => {
            setBaseline(cmp.baseline);
            setLoopRes(cmp.loop);
          },
          onError: (msg) => setError(msg),
        },
        ctrl.signal
      );
    } catch (err) {
      if ((err as Error).name !== "AbortError") {
        setError((err as Error).message || "Comparison failed");
      }
    } finally {
      setRunning(false);
      onRunningChange(false);
    }
  };

  return (
    <div className="stack-md">
      <div className="page-header">
        <div>
          <h1 className="page-title">Single-Shot NL2SQL vs. Self-Correcting ADK LoopAgent</h1>
          <p className="page-subtitle">
            Run identical analytics questions side by side—contrasting single-pass SQL generation
            against semantic <code className="mono">metrics.yaml</code> + dry-run byte guard +
            anti-fan-out self-correction.
          </p>
        </div>
      </div>

      <section className="card control-bar-flush" aria-label="Comparison controls">
        <div className="control-group control-group-grow">
          <label className="control-label" htmlFor="compare-question">
            Benchmark Question
          </label>
          <select
            id="compare-question"
            className="select-control"
            value={questionId}
            onChange={(e) => setQuestionId(e.target.value)}
          >
            {(pack?.questions ?? []).map((q) => (
              <option key={q.question_id} value={q.question_id}>
                {q.question_id}: {q.title} {q.fanout_trap ? "(Fan-Out Trap)" : ""}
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
            <option value="">Skip Independent Judge</option>
          </select>
        </div>

        <button
          type="button"
          className="btn btn-primary"
          onClick={handleRunCompare}
          disabled={running || !pack}
        >
          <Play size={14} aria-hidden="true" />
          {running ? "Comparing Both Arms..." : "Run Head-to-Head Comparison"}
        </button>
      </section>

      {error && (
        <div className="banner banner-danger" role="alert">
          <span>{error}</span>
        </div>
      )}

      {baseline && loopRes ? (
        <div className="two-col">
          {[
            { title: "Single-Shot NL2SQL Baseline", res: baseline, highlight: false },
            { title: "ADK 2.16 Self-Correcting LoopAgent", res: loopRes, highlight: true },
          ].map(({ title, res, highlight }) => (
            <section key={title} className="card stack-sm">
              <div className="card-header">
                <h2 className="card-title">
                  <GitCompareArrows size={14} aria-hidden="true" />
                  {title}
                </h2>
                <span className={`badge ${highlight && res.final_status === "CRITIQUE_PASSED" ? "badge-verified" : res.final_status === "CRITIQUE_PASSED" ? "badge-info" : "badge-danger"}`}>
                  {res.final_status} · {res.iterations.length} iter(s)
                </span>
              </div>
              <div className="row-wrap">
                <span className="badge">Latency: {formatDurationMs(res.total_latency_ms)}</span>
                <span className="badge">Engine: {formatUsd(res.engine_cost_usd)}</span>
                <span className="badge">
                  Grounded: {formatPercent(res.critique?.numeric_groundedness)}
                </span>
                {res.judge_scores && (
                  <span className="badge badge-verified">
                    Judge: {formatPercent(res.judge_scores.composite_score)}
                  </span>
                )}
              </div>
              <div className="narrative-box">{res.narrative}</div>
              <DataChart spec={res.chart_spec} rows={res.rows} />
              <SQLInspector result={res} packTitle={pack?.title ?? "Comparison"} />
            </section>
          ))}
        </div>
      ) : (
        <div className="banner banner-info">
          <span>
            Click <strong>Run Head-to-Head Comparison</strong> to compare SQL correctness,
            anti-fan-out discipline, numeric groundedness, and independent judge scores.
          </span>
        </div>
      )}
    </div>
  );
}
