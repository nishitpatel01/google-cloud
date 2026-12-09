import React, { useEffect, useRef, useState } from "react";
import { Scale, Play, ShieldCheck, AlertTriangle } from "lucide-react";
import { streamCompareTicket } from "../api/client";
import type {
  ComparisonPayload,
  DemoMode,
  ModelInfo,
  PackDetail,
  ReplaySpeed,
  StageEvent,
} from "../types/api";
import { CitedText } from "./VisualWidgets";

interface CompareTabProps {
  pack: PackDetail;
  models: ModelInfo[];
  mode: DemoMode;
  speed: ReplaySpeed;
  synthesisModel: string;
}

export const CompareTab: React.FC<CompareTabProps> = ({
  pack,
  models,
  mode,
  speed,
  synthesisModel,
}) => {
  const [ticketId, setTicketId] = useState<string>("");
  const [judgeModel, setJudgeModel] = useState<string>("vertex-genai-eval");
  const [running, setRunning] = useState<boolean>(false);
  const [stages, setStages] = useState<StageEvent[]>([]);
  const [comparison, setComparison] = useState<ComparisonPayload | null>(null);
  const [errorMsg, setErrorMsg] = useState<string>("");
  const abortRef = useRef<AbortController | null>(null);

  const judgeOptions = models.filter((m) => m.supports_judge);

  useEffect(() => {
    setTicketId(pack.tickets[0]?.ticket_id || "");
    setComparison(null);
    setStages([]);
    setErrorMsg("");
  }, [pack.pack_id]);

  // Ensure judge != synthesis automatically if user changes global synthesis model
  useEffect(() => {
    if (judgeModel === synthesisModel) {
      const alt = judgeOptions.find((m) => m.model_id !== synthesisModel);
      if (alt) setJudgeModel(alt.model_id);
    }
  }, [synthesisModel, judgeModel, judgeOptions]);

  const runCompare = async () => {
    const ticket = pack.tickets.find((t) => t.ticket_id === ticketId);
    if (!ticket) return;
    abortRef.current?.abort();
    const ctrl = new AbortController();
    abortRef.current = ctrl;

    setRunning(true);
    setErrorMsg("");
    setStages([]);
    setComparison(null);

    try {
      await streamCompareTicket(
        {
          pack_id: pack.pack_id,
          ticket_id: ticket.ticket_id,
          customer_message: ticket.customer_message,
          synthesis_model: synthesisModel,
          judge_model: judgeModel,
          mode,
          speed,
          image_asset: ticket.image_asset || undefined,
        },
        {
          onStage: (st) => {
            setStages((prev) => {
              const key = `${st.arm || ""}:${st.stage_id}`;
              const idx = prev.findIndex((x) => `${x.arm || ""}:${x.stage_id}` === key);
              if (idx >= 0) {
                const next = [...prev];
                next[idx] = st;
                return next;
              }
              return [...prev, st];
            });
          },
          onComparison: (cmp) => setComparison(cmp),
          onError: (msg) => setErrorMsg(msg),
        },
        ctrl.signal
      );
    } catch (err) {
      if ((err as Error).name !== "AbortError") {
        setErrorMsg((err as Error).message);
      }
    } finally {
      setRunning(false);
    }
  };

  return (
    <div className="card">
      <div className="card-header">
        <h2 className="card-title">
          <Scale size={18} /> Head-to-Head Comparison: ADK 2.16 Omnichannel Assist vs. Single-Shot Bot
        </h2>
        <span className="badge badge-sage">Independent Judge Enforced (judge != synthesis)</span>
      </div>

      <div className="form-row">
        <div className="form-field">
          <label htmlFor="cmp-ticket-select">Benchmark Ticket</label>
          <select
            id="cmp-ticket-select"
            className="select-input"
            value={ticketId}
            onChange={(e) => setTicketId(e.target.value)}
          >
            {pack.tickets.map((t) => (
              <option key={t.ticket_id} value={t.ticket_id}>
                [{t.ticket_id}] {t.title}
              </option>
            ))}
          </select>
        </div>
        <div className="form-field">
          <label htmlFor="cmp-judge-select">Independent Evaluation Judge</label>
          <select
            id="cmp-judge-select"
            className="select-input"
            value={judgeModel}
            onChange={(e) => setJudgeModel(e.target.value)}
          >
            {judgeOptions.map((m) => (
              <option key={m.model_id} value={m.model_id} disabled={m.model_id === synthesisModel}>
                {m.display_name} {m.model_id === synthesisModel ? "(disabled = synthesis)" : ""}
              </option>
            ))}
          </select>
        </div>
        <button type="button" className="btn btn-primary" onClick={runCompare} disabled={running}>
          <Play size={14} /> {running ? "Comparing Engines..." : "Run Head-to-Head Comparison"}
        </button>
      </div>

      {errorMsg && (
        <>
          <div className="spacer-sm" />
          <div className="alert-error">{errorMsg}</div>
        </>
      )}

      {stages.length > 0 && (
        <div className="stage-list">
          {stages.map((st, idx) => (
            <div key={`${st.arm}-${st.stage_id}-${idx}`} className={`stage-row ${st.status}`}>
              <div>
                <span className="badge badge-neutral">{(st.arm || "eval").toUpperCase()}</span>{" "}
                <strong>{st.label}</strong>
                <div className="muted-text">{st.detail}</div>
              </div>
              <span className="badge badge-neutral">{st.duration_ms}ms</span>
            </div>
          ))}
        </div>
      )}

      {comparison && (
        <>
          <div className="spacer-md" />
          <div className="two-col-grid">
            {[
              {
                title: "Flagship: Google ADK 2.16 Omnichannel Assist",
                data: comparison.adk,
                badgeClass: "badge-sage",
                icon: <ShieldCheck size={16} />,
              },
              {
                title: "Baseline: Naive Single-Shot Chatbot",
                data: comparison.baseline,
                badgeClass: "badge-terracotta",
                icon: <AlertTriangle size={16} />,
              },
            ].map((arm) => (
              <div key={arm.title} className="card-subtle">
                <div className="ticket-item-top">
                  <strong>
                    {arm.icon} {arm.title}
                  </strong>
                  <span className={`badge ${arm.badgeClass}`}>{arm.data.routing_state}</span>
                </div>
                <div className="spacer-sm" />
                <div className="kpi-chips">
                  <div className="kpi-chip">
                    <span className="kpi-chip-label">Composite</span>
                    <span className="kpi-chip-value">
                      {((arm.data.judge_scores?.composite_score ?? 0) * 100).toFixed(0)}%
                    </span>
                  </div>
                  <div className="kpi-chip">
                    <span className="kpi-chip-label">Citation Prec.</span>
                    <span className="kpi-chip-value">
                      {((arm.data.critic_verdict?.citation_precision ?? 0) * 100).toFixed(0)}%
                    </span>
                  </div>
                  <div className="kpi-chip">
                    <span className="kpi-chip-label">Engine $</span>
                    <span className="kpi-chip-value">${arm.data.engine_cost_usd.toFixed(5)}</span>
                  </div>
                  <div className="kpi-chip">
                    <span className="kpi-chip-label">Judge $</span>
                    <span className="kpi-chip-value">
                      ${(arm.data.judge_scores?.judge_cost_usd ?? 0).toFixed(5)}
                    </span>
                  </div>
                </div>
                <div className="section-label">Customer Response</div>
                <div className="reply-box">
                  <CitedText text={arm.data.customer_reply} />
                </div>
                {arm.data.judge_scores && (
                  <>
                    <div className="section-label">
                      Independent Judge Breakdown ({arm.data.judge_scores.judge_model})
                    </div>
                    <div className="muted-text">
                      Routing: {(arm.data.judge_scores.deflection_and_routing_accuracy * 100).toFixed(0)}% ·
                      Groundedness: {(arm.data.judge_scores.citation_groundedness * 100).toFixed(0)}% ·
                      Policy &amp; Empathy: {(arm.data.judge_scores.policy_and_empathy_safety * 100).toFixed(0)}%
                    </div>
                    <p className="muted-text">{arm.data.judge_scores.rationale}</p>
                  </>
                )}
              </div>
            ))}
          </div>
        </>
      )}
    </div>
  );
};
