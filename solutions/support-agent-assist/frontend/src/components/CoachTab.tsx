import React, { useEffect, useState } from "react";
import { Award, BookOpen, CheckCircle2, GraduationCap, Sparkles } from "lucide-react";
import { evaluateCoach, fetchHeatmap } from "../api/client";
import type {
  CoachTurnEvaluation,
  DemoMode,
  PackDetail,
  TeamHeatmapResponse,
} from "../types/api";
import { CitedText, CompetencyRadarSVG } from "./VisualWidgets";

interface CoachTabProps {
  pack: PackDetail;
  mode: DemoMode;
  synthesisModel: string;
}

export const CoachTab: React.FC<CoachTabProps> = ({ pack, mode, synthesisModel }) => {
  const [scenarioId, setScenarioId] = useState<string>("");
  const [learnerId, setLearnerId] = useState<string>("rep-jordan");
  const [answer, setAnswer] = useState<string>("");
  const [evaluation, setEvaluation] = useState<CoachTurnEvaluation | null>(null);
  const [heatmap, setHeatmap] = useState<TeamHeatmapResponse | null>(null);
  const [busy, setBusy] = useState<boolean>(false);
  const [errorMsg, setErrorMsg] = useState<string>("");

  useEffect(() => {
    const first = pack.coach_scenarios[0];
    setScenarioId(first?.scenario_id || "");
    setAnswer("");
    setEvaluation(null);
    setErrorMsg("");
    fetchHeatmap(pack.pack_id)
      .then(setHeatmap)
      .catch((e) => setErrorMsg((e as Error).message));
  }, [pack.pack_id]);

  const currentScenario = pack.coach_scenarios.find((s) => s.scenario_id === scenarioId) || pack.coach_scenarios[0];
  const selectedLearner = heatmap?.learners.find((l) => l.learner_id === learnerId) || heatmap?.learners[0];

  const handleEvaluate = async () => {
    if (!currentScenario || !answer.trim()) return;
    setBusy(true);
    setErrorMsg("");
    try {
      const resp = await evaluateCoach({
        pack_id: pack.pack_id,
        scenario_id: currentScenario.scenario_id,
        learner_id: learnerId,
        learner_answer: answer,
        synthesis_model: synthesisModel,
        mode,
      });
      setEvaluation(resp.evaluation);
      setHeatmap(resp.heatmap);
    } catch (err) {
      setErrorMsg((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const heatClass = (score: number) =>
    score >= 0.8 ? "heat-high" : score >= 0.65 ? "heat-mid" : "heat-low";

  return (
    <div className="split-grid">
      {/* LEFT: Adaptive Socratic Tutor & Auditor Roleplay */}
      <section className="card">
        <div className="card-header">
          <h2 className="card-title">
            <GraduationCap size={18} /> Adaptive SOP Mastery Coach (Same Grounded KB)
          </h2>
          <span className="badge badge-sage">Firestore + BQ Competency</span>
        </div>

        <div className="form-row">
          <div className="form-field">
            <label htmlFor="coach-learner-select">Active Learner</label>
            <select
              id="coach-learner-select"
              className="select-input"
              value={learnerId}
              onChange={(e) => setLearnerId(e.target.value)}
            >
              {(heatmap?.learners || []).map((l) => (
                <option key={l.learner_id} value={l.learner_id}>
                  {l.learner_name} ({l.role})
                </option>
              ))}
            </select>
          </div>
          <div className="form-field">
            <label htmlFor="coach-scenario-select">Quiz / Roleplay Drill</label>
            <select
              id="coach-scenario-select"
              className="select-input"
              value={scenarioId}
              onChange={(e) => {
                setScenarioId(e.target.value);
                setEvaluation(null);
              }}
            >
              {pack.coach_scenarios.map((s) => (
                <option key={s.scenario_id} value={s.scenario_id}>
                  {s.title} ({s.mode})
                </option>
              ))}
            </select>
          </div>
        </div>

        {currentScenario && (
          <>
            <div className="spacer-sm" />
            <div className="card-subtle">
              <div className="ticket-item-top">
                <strong>{currentScenario.title}</strong>
                <div className="ticket-meta">
                  <span className="badge badge-slate">{currentScenario.mode}</span>
                  <span className="badge badge-ochre">{currentScenario.difficulty}</span>
                </div>
              </div>
              <p>{currentScenario.opening_situation}</p>
              <div className="muted-text">
                Required SOP / KB Clauses:{" "}
                {currentScenario.required_clause_ids.map((cid) => (
                  <span key={cid} className="kb-cite-chip">
                    [KB:{cid}]
                  </span>
                ))}
              </div>
            </div>

            <div className="section-label">Your Response (Cite exact [KB:...] clauses for full mastery)</div>
            <textarea
              className="textarea-input"
              aria-label="Learner coach answer"
              value={answer}
              onChange={(e) => setAnswer(e.target.value)}
              placeholder="Explain the exact troubleshooting or compliance policy steps and cite [KB:...] anchors..."
            />

            <div className="spacer-sm" />
            <div className="form-row">
              <button
                type="button"
                className="btn btn-primary"
                onClick={handleEvaluate}
                disabled={busy || !answer.trim()}
              >
                <Sparkles size={14} /> {busy ? "Grading against SOP Rubric..." : "Submit for Mastery Evaluation"}
              </button>
              <button
                type="button"
                className="btn btn-secondary"
                onClick={() => setAnswer(currentScenario.sample_strong_answer)}
              >
                <BookOpen size={14} /> Load Strong Sample Answer
              </button>
            </div>
          </>
        )}

        {errorMsg && (
          <>
            <div className="spacer-sm" />
            <div className="alert-error">{errorMsg}</div>
          </>
        )}

        {evaluation && (
          <>
            <div className="spacer-md" />
            <div
              className={`verdict-banner ${
                evaluation.state === "CERTIFIED" ? "deflected" : "handoff"
              }`}
            >
              <div>
                <strong>
                  {evaluation.state === "CERTIFIED" ? (
                    <>
                      <CheckCircle2 size={15} /> CERTIFIED MASTERY ({Math.round(evaluation.score * 100)}%)
                    </>
                  ) : (
                    <>COACHING IN PROGRESS ({Math.round(evaluation.score * 100)}%)</>
                  )}
                </strong>
                <div className="muted-text">
                  Topic: {evaluation.topic} · Cost ${evaluation.engine_cost_usd.toFixed(5)}
                </div>
              </div>
              <span className="badge badge-neutral">{evaluation.session_id}</span>
            </div>

            <div className="reply-box">
              <CitedText text={evaluation.socratic_feedback} />
            </div>

            <div className="spacer-sm" />
            <div className="ticket-meta">
              {evaluation.passed_clause_ids.map((cid) => (
                <span key={cid} className="badge badge-sage">
                  Passed: {cid}
                </span>
              ))}
              {evaluation.missed_clause_ids.map((cid) => (
                <span key={cid} className="badge badge-terracotta">
                  Missed: {cid}
                </span>
              ))}
            </div>

            {evaluation.next_challenge_prompt && (
              <>
                <div className="section-label">Adaptive Socratic Follow-Up Challenge</div>
                <div className="card-subtle">{evaluation.next_challenge_prompt}</div>
              </>
            )}
          </>
        )}
      </section>

      {/* RIGHT: SVG Skill Radar & Manager Team Readiness Heatmap */}
      <aside className="card">
        <div className="card-header">
          <h2 className="card-title">
            <Award size={18} /> Manager Team Readiness Heatmap &amp; Skill Radar
          </h2>
          {heatmap && (
            <span className="badge badge-sage">
              {heatmap.certified_count}/{heatmap.total_learners} Certified (&ge;80%)
            </span>
          )}
        </div>

        {heatmap && selectedLearner && (
          <>
            <CompetencyRadarSVG
              topics={heatmap.topics}
              learnerScores={selectedLearner.topic_scores}
              teamAverages={heatmap.topic_averages}
              learnerName={selectedLearner.learner_name}
            />

            <div className="section-label">Cohort Mastery Matrix (Updates Live on Evaluation)</div>
            <div className="data-table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Team Member</th>
                    {heatmap.topics.map((t) => (
                      <th key={t}>{t.replace(/_/g, " ")}</th>
                    ))}
                    <th>Readiness</th>
                  </tr>
                </thead>
                <tbody>
                  {heatmap.learners.map((l) => (
                    <tr key={l.learner_id}>
                      <td>
                        <strong>{l.learner_name}</strong>
                        <div className="muted-text">{l.role}</div>
                      </td>
                      {heatmap.topics.map((t) => {
                        const val = l.topic_scores[t] ?? 0;
                        return (
                          <td key={t}>
                            <span className={`heat-cell ${heatClass(val)}`}>
                              {Math.round(val * 100)}%
                            </span>
                          </td>
                        );
                      })}
                      <td>
                        <span className={`badge ${l.certified ? "badge-sage" : "badge-ochre"}`}>
                          {Math.round(l.overall_readiness * 100)}%{" "}
                          {l.certified ? "CERT" : "IN PROG"}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}
      </aside>
    </div>
  );
};
