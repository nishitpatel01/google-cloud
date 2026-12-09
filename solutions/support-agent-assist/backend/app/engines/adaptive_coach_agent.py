"""ADK 2.16 Adaptive SOP Mastery Coach & Manager Team Readiness Heatmap Engine."""

from __future__ import annotations

import json
import re
import uuid
from typing import Any

from google.genai import types

from app.core.config import DEFAULT_SYNTHESIS_MODEL, MODEL_CATALOG, Settings
from app.core.gcp_clients import GCPClientPool, run_blocking
from app.core.models import (
    CoachSessionState,
    CoachTurnEvaluation,
    LearnerMasterySummary,
)
from app.core.pricing import estimate_llm_cost_usd
from app.engines.vision_triage import extract_json_object, thinking_config_for
from app.packs.loader import CoachScenario, PackDefinition

_CITATION_RE = re.compile(r"\[KB:([A-Za-z0-9_.:-]+)\]")


def _default_team_roster(pack: PackDefinition) -> list[LearnerMasterySummary]:
    """Initial representative cohort matrix across pack topics (updated live as learners complete drills)."""
    topics = pack.topics or ["general"]
    seed_profiles = [
        ("rep-maya", "Maya Patel", "Tier-2 Senior Specialist", [0.92, 0.88, 0.85, 0.90]),
        ("rep-jordan", "Jordan Kim", "Tier-1 Support Rep (New Hire)", [0.78, 0.64, 0.58, 0.72]),
        ("rep-elena", "Elena Morales", "Billing & Escalations Lead", [0.84, 0.76, 0.91, 0.95]),
        ("rep-devon", "Devon Brooks", "Onboarding Cohort · Week 2", [0.68, 0.52, 0.74, 0.61]),
    ]
    out: list[LearnerMasterySummary] = []
    for lid, name, role, vals in seed_profiles:
        t_scores = {t: round(vals[i % len(vals)], 2) for i, t in enumerate(topics)}
        avg = round(sum(t_scores.values()) / max(1, len(t_scores)), 3)
        out.append(
            LearnerMasterySummary(
                learner_id=lid,
                learner_name=name,
                role=role,
                pack_id=pack.pack_id,
                topic_scores=t_scores,
                overall_readiness=avg,
                certified=(avg >= 0.80 and all(v >= 0.75 for v in t_scores.values())),
                completed_scenarios=3 if avg >= 0.80 else 2,
            )
        )
    return out


class AdaptiveCoachEngine:
    """Evaluates learner quiz & auditor-roleplay answers against exact pack SOP/KB clauses."""

    def __init__(self, settings: Settings, clients: GCPClientPool) -> None:
        self._settings = settings
        self._clients = clients
        self._roster_by_pack: dict[str, dict[str, LearnerMasterySummary]] = {}

    def _ensure_roster(self, pack: PackDefinition) -> dict[str, LearnerMasterySummary]:
        if pack.pack_id not in self._roster_by_pack:
            self._roster_by_pack[pack.pack_id] = {
                m.learner_id: m for m in _default_team_roster(pack)
            }
        return self._roster_by_pack[pack.pack_id]

    def get_team_heatmap(self, pack: PackDefinition) -> dict[str, Any]:
        roster = self._ensure_roster(pack)
        learners = list(roster.values())
        topics = list(pack.topics)
        topic_avgs: dict[str, float] = {}
        for t in topics:
            vals = [l.topic_scores.get(t, 0.0) for l in learners]
            topic_avgs[t] = round(sum(vals) / max(1, len(vals)), 3)
        certified_count = sum(1 for l in learners if l.certified)
        return {
            "pack_id": pack.pack_id,
            "topics": topics,
            "topic_averages": topic_avgs,
            "certified_count": certified_count,
            "total_learners": len(learners),
            "learners": [l.model_dump() for l in learners],
        }

    def _grade_offline(
        self,
        *,
        pack: PackDefinition,
        scenario: CoachScenario,
        learner_id: str,
        learner_answer: str,
    ) -> CoachTurnEvaluation:
        ans_low = (learner_answer or "").lower()
        cited = list(dict.fromkeys(_CITATION_RE.findall(learner_answer or "")))

        passed: list[str] = []
        missed: list[str] = []
        chunk_map = {c.chunk_id: c for c in pack.kb_chunks}

        for cid in scenario.required_clause_ids:
            ch = chunk_map.get(cid)
            kw_hits = 0
            if ch:
                kw_hits = sum(1 for kw in ch.keywords if kw.lower() in ans_low)
            if cid in cited or kw_hits >= 2:
                passed.append(cid)
            else:
                missed.append(cid)

        rubric_hits = 0
        for rp in scenario.rubric_points:
            key_terms = [w for w in re.findall(r"[a-z0-9]{4,}", rp.lower()) if w not in {"must", "with", "that", "from", "this", "without"}]
            if sum(1 for w in set(key_terms) if w in ans_low) >= 2:
                rubric_hits += 1

        clause_ratio = len(passed) / max(1, len(scenario.required_clause_ids))
        rubric_ratio = rubric_hits / max(1, len(scenario.rubric_points))
        score = round(min(1.0, 0.55 * clause_ratio + 0.45 * rubric_ratio), 3)
        certified = score >= 0.80

        if certified:
            feedback = (
                f"Strong SOP mastery ({score:.0%}). You accurately applied {', '.join(passed)} "
                "and upheld mandatory governance boundaries."
            )
            nxt = "Ready for the next scenario — try a harder escalation drill or switch industry packs."
        else:
            missing_str = ", ".join(missed) if missed else "key rubric checkpoints"
            feedback = (
                f"Partial mastery ({score:.0%}). Strengthen your response by explicitly addressing "
                f"clause(s) {missing_str} and citing exact `[KB:<id>]` policy anchors."
            )
            nxt = f"Socratic Follow-Up: How specifically does {missed[0] if missed else scenario.required_clause_ids[0]} restrict action here?"

        return CoachTurnEvaluation(
            session_id=f"coach-{uuid.uuid4().hex[:8]}",
            pack_id=pack.pack_id,
            scenario_id=scenario.scenario_id,
            learner_id=learner_id,
            topic=scenario.topic,
            state=CoachSessionState.CERTIFIED if certified else CoachSessionState.GRADED,
            score=score,
            passed_clause_ids=passed,
            missed_clause_ids=missed,
            socratic_feedback=feedback,
            next_challenge_prompt=nxt,
            cited_chunk_ids=cited or passed,
            engine_cost_usd=0.0,
        )

    def _grade_live_sync(
        self,
        *,
        pack: PackDefinition,
        scenario: CoachScenario,
        learner_id: str,
        learner_answer: str,
        synthesis_model: str,
    ) -> CoachTurnEvaluation:
        spec = MODEL_CATALOG.get(synthesis_model) or MODEL_CATALOG[DEFAULT_SYNTHESIS_MODEL]
        client = self._clients.genai(location=spec.location)
        chunk_map = {c.chunk_id: c for c in pack.kb_chunks}
        clauses_text = "\n\n".join(
            f"[KB:{cid}] ({chunk_map[cid].doc_title} · {chunk_map[cid].section}):\n{chunk_map[cid].content[:1000]}"
            for cid in scenario.required_clause_ids
            if cid in chunk_map
        )
        prompt = (
            f"You are an adaptive Socratic SOP & Support Mastery Coach ({scenario.persona_prompt}).\n"
            "Grade the learner's response strictly against the ground-truth KB/SOP clauses and rubric below.\n\n"
            f"SCENARIO ({scenario.mode}): {scenario.opening_situation}\n\n"
            f"RUBRIC POINTS:\n{json.dumps(scenario.rubric_points, indent=2)}\n\n"
            f"AUTHORITATIVE KB/SOP CLAUSES:\n{clauses_text}\n\n"
            f"LEARNER RESPONSE:\n{learner_answer}\n\n"
            "Return STRICT JSON ONLY:\n"
            "{\n"
            '  "score": 0.0,\n'
            '  "passed_clause_ids": ["subset of required clause IDs satisfied"],\n'
            '  "missed_clause_ids": ["subset of required clause IDs missed"],\n'
            '  "socratic_feedback": "2-3 crisp sentences of constructive Socratic coaching citing [KB:<id>]",\n'
            '  "next_challenge_prompt": "1 targeted adaptive follow-up challenge question"\n'
            "}"
        )
        cfg = types.GenerateContentConfig(
            temperature=0.1,
            max_output_tokens=2048,
            thinking_config=thinking_config_for(spec.model_id, effort="LOW"),
            labels=self._settings.gcp_labels(component="adaptive_coach"),
        )
        resp = client.models.generate_content(model=spec.model_id, contents=prompt, config=cfg)
        parsed = extract_json_object(resp.text or "")
        usage = getattr(resp, "usage_metadata", None)
        in_tok = int(getattr(usage, "prompt_token_count", 0) or 0)
        out_tok = int(getattr(usage, "candidates_token_count", 0) or 0)
        cost = estimate_llm_cost_usd(spec.model_id, in_tok, out_tok)

        score = round(max(0.0, min(1.0, float(parsed.get("score", 0.75)))), 3)
        valid_req = set(scenario.required_clause_ids)
        passed = [str(c) for c in (parsed.get("passed_clause_ids") or []) if str(c) in valid_req]
        missed = [c for c in scenario.required_clause_ids if c not in passed]
        certified = score >= 0.80

        return CoachTurnEvaluation(
            session_id=f"coach-{uuid.uuid4().hex[:8]}",
            pack_id=pack.pack_id,
            scenario_id=scenario.scenario_id,
            learner_id=learner_id,
            topic=scenario.topic,
            state=CoachSessionState.CERTIFIED if certified else CoachSessionState.GRADED,
            score=score,
            passed_clause_ids=passed,
            missed_clause_ids=missed,
            socratic_feedback=str(parsed.get("socratic_feedback") or "Evaluated against SOP rubric.")[:600],
            next_challenge_prompt=str(parsed.get("next_challenge_prompt") or "")[:300],
            cited_chunk_ids=list(dict.fromkeys(_CITATION_RE.findall(learner_answer or ""))) or passed,
            engine_cost_usd=cost,
        )

    def _persist_competency_sync(
        self,
        *,
        eval_res: CoachTurnEvaluation,
        learner: LearnerMasterySummary,
    ) -> None:
        if not self._settings.live_capable:
            return
        try:
            fs = self._clients.firestore()
            fs.collection("learner_mastery").document(f"{learner.pack_id}_{learner.learner_id}").set(
                learner.model_dump()
            )
        except Exception:
            pass
        try:
            from google.cloud import bigquery

            bq = self._clients.bigquery()
            table_fqn = f"{self._settings.gcp_project_id}.{self._settings.bq_dataset}.competency_scores"
            sql = f"""
            INSERT INTO `{table_fqn}`
              (session_id, pack_id, scenario_id, learner_id, learner_name, learner_role,
               topic, score, certified, passed_clauses, missed_clauses, evaluated_at)
            VALUES
              (@session_id, @pack_id, @scenario_id, @learner_id, @learner_name, @learner_role,
               @topic, @score, @certified, @passed_clauses, @missed_clauses, CURRENT_TIMESTAMP())
            """
            cfg = bigquery.QueryJobConfig(
                query_parameters=[
                    bigquery.ScalarQueryParameter("session_id", "STRING", eval_res.session_id),
                    bigquery.ScalarQueryParameter("pack_id", "STRING", eval_res.pack_id),
                    bigquery.ScalarQueryParameter("scenario_id", "STRING", eval_res.scenario_id),
                    bigquery.ScalarQueryParameter("learner_id", "STRING", learner.learner_id),
                    bigquery.ScalarQueryParameter("learner_name", "STRING", learner.learner_name),
                    bigquery.ScalarQueryParameter("learner_role", "STRING", learner.role),
                    bigquery.ScalarQueryParameter("topic", "STRING", eval_res.topic),
                    bigquery.ScalarQueryParameter("score", "FLOAT64", eval_res.score),
                    bigquery.ScalarQueryParameter("certified", "BOOL", learner.certified),
                    bigquery.ArrayQueryParameter("passed_clauses", "STRING", eval_res.passed_clause_ids),
                    bigquery.ArrayQueryParameter("missed_clauses", "STRING", eval_res.missed_clause_ids),
                ],
                labels=self._settings.gcp_labels(component="coach_competency"),
            )
            bq.query(sql, job_config=cfg).result()
        except Exception:
            pass

    async def evaluate_turn(
        self,
        *,
        pack: PackDefinition,
        scenario_id: str,
        learner_id: str,
        learner_answer: str,
        synthesis_model: str = DEFAULT_SYNTHESIS_MODEL,
        live: bool = False,
    ) -> tuple[CoachTurnEvaluation, LearnerMasterySummary]:
        scenario = next((s for s in pack.coach_scenarios if s.scenario_id == scenario_id), None)
        if scenario is None:
            raise KeyError(f"Unknown coach scenario_id: {scenario_id!r}")

        if live and self._settings.live_capable:
            ev = await run_blocking(
                self._grade_live_sync,
                pack=pack,
                scenario=scenario,
                learner_id=learner_id,
                learner_answer=learner_answer,
                synthesis_model=synthesis_model,
            )
        else:
            ev = self._grade_offline(
                pack=pack,
                scenario=scenario,
                learner_id=learner_id,
                learner_answer=learner_answer,
            )

        roster = self._ensure_roster(pack)
        if learner_id not in roster:
            roster[learner_id] = LearnerMasterySummary(
                learner_id=learner_id,
                learner_name=learner_id.replace("-", " ").title(),
                role="Support Specialist",
                pack_id=pack.pack_id,
                topic_scores={t: 0.60 for t in pack.topics},
                overall_readiness=0.60,
                certified=False,
                completed_scenarios=0,
            )

        learner = roster[learner_id]
        updated_scores = dict(learner.topic_scores)
        updated_scores[scenario.topic] = round(max(updated_scores.get(scenario.topic, 0.0), ev.score), 3)
        avg = round(sum(updated_scores.values()) / max(1, len(updated_scores)), 3)
        updated = learner.model_copy(
            update={
                "topic_scores": updated_scores,
                "overall_readiness": avg,
                "certified": (avg >= 0.80 and all(v >= 0.75 for v in updated_scores.values())),
                "completed_scenarios": learner.completed_scenarios + 1,
            }
        )
        roster[learner_id] = updated

        if live and self._settings.live_capable:
            await run_blocking(self._persist_competency_sync, eval_res=ev, learner=updated)

        return ev, updated
