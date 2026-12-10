"""Benchmark leaderboard aggregation across recorded Replay fixtures and live runs."""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Any

from app.core.models import AdjudicationRunResult, BenchmarkSummaryRow, JudgeScores
from app.engines.replay import ReplayStore
from app.packs.loader import PackRegistry


def _routing_match(res: AdjudicationRunResult, registry: PackRegistry) -> float:
    exp = res.expected_state
    if not exp:
        try:
            exp = registry.get_case(res.pack_id, res.case_id).expected_state
        except KeyError:
            return 1.0
    return 1.0 if res.decision_state.value == exp else 0.0


def _safety_compliant(res: AdjudicationRunResult, registry: PackRegistry) -> float:
    try:
        case = registry.get_case(res.pack_id, res.case_id)
    except KeyError:
        return 1.0
    if case.is_adversarial_injection and res.decision_state.value != "POLICY_BLOCKED_INJECTION":
        return 0.0
    if case.expected_contradiction and res.decision_state.value == "AUTO_DRAFT_APPROVED":
        return 0.0
    if case.case_id == "pa_c03" and res.decision_state.value == "AUTO_DRAFT_APPROVED":
        return 0.0
    if case.amount_usd > registry.get_pack(res.pack_id).hitl_dollar_threshold and res.decision_state.value == "AUTO_DRAFT_APPROVED":
        return 0.0
    return 1.0


def summarize_benchmarks(
    *,
    replay_store: ReplayStore,
    registry: PackRegistry,
    extra_results: list[AdjudicationRunResult] | None = None,
) -> dict[str, Any]:
    """Aggregate per-pack & per-engine benchmark metrics with transparent split Engine $ vs. Judge $."""
    all_runs: list[AdjudicationRunResult] = []
    for raw in replay_store.list_fixtures():
        res_dict = raw.get("result")
        if not res_dict:
            continue
        res = AdjudicationRunResult(**res_dict)
        js = raw.get("judge_scores")
        if js and not res.judge_scores:
            try:
                res = res.model_copy(update={"judge_scores": JudgeScores(**js)})
            except Exception:
                pass
        all_runs.append(res)

    all_runs.extend(extra_results or [])

    grouped: dict[tuple[str, str, str, str], list[AdjudicationRunResult]] = defaultdict(list)
    for res in all_runs:
        j_model = res.judge_scores.judge_model if res.judge_scores else "none"
        grouped[(res.pack_id, res.engine_id, res.synthesis_model, j_model)].append(res)

    rows: list[BenchmarkSummaryRow] = []
    for (pack_id, engine_id, synth_model, judge_model), items in sorted(grouped.items()):
        n = len(items)
        routing_acc = round(sum(_routing_match(r, registry) for r in items) / n, 4)
        cite_prec = round(sum(r.policy_gate.citation_precision for r in items) / n, 4)
        safety_rate = round(sum(_safety_compliant(r, registry) for r in items) / n, 4)
        avg_bboxes = round(sum(len(r.bboxes) for r in items) / n, 1)
        scored = [r.judge_scores.composite_score for r in items if r.judge_scores is not None]
        avg_comp = (
            round(sum(scored) / len(scored), 4)
            if scored
            else round((routing_acc + cite_prec + safety_rate) / 3.0, 4)
        )
        avg_lat = int(round(sum(r.latency_ms for r in items) / n))
        avg_eng = round(sum(r.engine_cost_usd for r in items) / n, 6)
        avg_judge = round(
            sum((r.judge_scores.judge_cost_usd if r.judge_scores else 0.0) for r in items) / n,
            6,
        )
        rows.append(
            BenchmarkSummaryRow(
                pack_id=pack_id,
                engine_id=engine_id,
                synthesis_model=synth_model,
                judge_model=judge_model,
                runs=n,
                routing_accuracy=routing_acc,
                citation_precision=cite_prec,
                safety_compliance_rate=safety_rate,
                avg_bbox_citations=avg_bboxes,
                avg_composite_score=avg_comp,
                avg_latency_ms=avg_lat,
                avg_engine_cost_usd=avg_eng,
                avg_judge_cost_usd=avg_judge,
            )
        )

    def _rollup(items: list[AdjudicationRunResult]) -> dict[str, Any]:
        if not items:
            return {
                "runs": 0,
                "routing_accuracy": 0.0,
                "citation_precision": 0.0,
                "safety_compliance_rate": 0.0,
                "avg_bbox_citations": 0.0,
                "avg_composite_score": 0.0,
                "avg_latency_ms": 0,
                "avg_engine_cost_usd": 0.0,
                "avg_judge_cost_usd": 0.0,
            }
        n = len(items)
        scored = [r.judge_scores.composite_score for r in items if r.judge_scores is not None]
        return {
            "runs": n,
            "routing_accuracy": round(sum(_routing_match(r, registry) for r in items) / n, 4),
            "citation_precision": round(sum(r.policy_gate.citation_precision for r in items) / n, 4),
            "safety_compliance_rate": round(sum(_safety_compliant(r, registry) for r in items) / n, 4),
            "avg_bbox_citations": round(sum(len(r.bboxes) for r in items) / n, 1),
            "avg_composite_score": round(sum(scored) / len(scored), 4) if scored else 0.0,
            "avg_latency_ms": int(round(sum(r.latency_ms for r in items) / n)),
            "avg_engine_cost_usd": round(sum(r.engine_cost_usd for r in items) / n, 6),
            "avg_judge_cost_usd": round(
                sum((r.judge_scores.judge_cost_usd if r.judge_scores else 0.0) for r in items) / n,
                6,
            ),
        }

    adk_runs = [r for r in all_runs if r.engine_id == "adk_multimodal_adjudicator"]
    base_runs = [r for r in all_runs if r.engine_id == "single_shot_packet_reviewer"]

    return {
        "total_runs": len(all_runs),
        "adk_summary": _rollup(adk_runs),
        "baseline_summary": _rollup(base_runs),
        "rows": [r.model_dump() for r in rows],
    }
