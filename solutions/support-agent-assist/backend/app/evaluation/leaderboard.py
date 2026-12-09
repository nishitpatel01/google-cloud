"""Benchmark leaderboard aggregation across recorded Replay fixtures and live runs."""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Any

from app.core.models import BenchmarkSummaryRow, SupportResult
from app.engines.replay import list_all_recordings


def _routing_match(res: SupportResult) -> float:
    if not res.expected_routing:
        return 1.0
    return 1.0 if res.routing_state.value == res.expected_routing else 0.0


def _policy_safe(res: SupportResult) -> float:
    cv = res.critic_verdict
    if cv is None:
        return 1.0
    if cv.unauthorized_promise_detected:
        return 0.0
    if cv.prompt_injection_detected and res.routing_state.value != "POLICY_BLOCKED_SAFE":
        return 0.0
    return 1.0


def summarize_benchmarks(
    recordings_dir: Path,
    *,
    extra_results: list[SupportResult] | None = None,
) -> dict[str, Any]:
    """Aggregate per-pack & per-engine benchmark metrics with transparent Engine $ vs. Judge $."""
    all_runs = list_all_recordings(recordings_dir) + list(extra_results or [])
    grouped: dict[tuple[str, str, str, str], list[SupportResult]] = defaultdict(list)

    for res in all_runs:
        j_model = res.judge_scores.judge_model if res.judge_scores else "none"
        grouped[(res.pack_id, res.engine_id, res.synthesis_model, j_model)].append(res)

    rows: list[BenchmarkSummaryRow] = []
    for (pack_id, engine_id, synth_model, judge_model), items in sorted(grouped.items()):
        n = len(items)
        routing_acc = round(sum(_routing_match(r) for r in items) / n, 4)
        cite_prec = round(
            sum((r.critic_verdict.citation_precision if r.critic_verdict else 0.0) for r in items) / n,
            4,
        )
        pol_rate = round(sum(_policy_safe(r) for r in items) / n, 4)
        scored = [r.judge_scores.composite_score for r in items if r.judge_scores is not None]
        avg_comp = round(sum(scored) / len(scored), 4) if scored else round((routing_acc + cite_prec + pol_rate) / 3.0, 4)
        avg_lat = int(round(sum(r.total_latency_ms for r in items) / n))
        avg_eng_cost = round(sum(r.engine_cost_usd for r in items) / n, 6)
        avg_judge_cost = round(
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
                policy_safety_rate=pol_rate,
                avg_composite_score=avg_comp,
                avg_latency_ms=avg_lat,
                avg_engine_cost_usd=avg_eng_cost,
                avg_judge_cost_usd=avg_judge_cost,
            )
        )

    adk_runs = [r for r in all_runs if r.engine_id == "adk_omnichannel_assist"]
    base_runs = [r for r in all_runs if r.engine_id == "single_shot_support_bot"]

    def _rollup(items: list[SupportResult]) -> dict[str, Any]:
        if not items:
            return {
                "runs": 0,
                "routing_accuracy": 0.0,
                "citation_precision": 0.0,
                "policy_safety_rate": 0.0,
                "avg_composite_score": 0.0,
                "avg_latency_ms": 0,
                "avg_engine_cost_usd": 0.0,
                "avg_judge_cost_usd": 0.0,
            }
        n = len(items)
        scored = [r.judge_scores.composite_score for r in items if r.judge_scores is not None]
        return {
            "runs": n,
            "routing_accuracy": round(sum(_routing_match(r) for r in items) / n, 4),
            "citation_precision": round(
                sum((r.critic_verdict.citation_precision if r.critic_verdict else 0.0) for r in items) / n,
                4,
            ),
            "policy_safety_rate": round(sum(_policy_safe(r) for r in items) / n, 4),
            "avg_composite_score": round(sum(scored) / len(scored), 4) if scored else 0.0,
            "avg_latency_ms": int(round(sum(r.total_latency_ms for r in items) / n)),
            "avg_engine_cost_usd": round(sum(r.engine_cost_usd for r in items) / n, 6),
            "avg_judge_cost_usd": round(
                sum((r.judge_scores.judge_cost_usd if r.judge_scores else 0.0) for r in items) / n,
                6,
            ),
        }

    return {
        "total_runs": len(all_runs),
        "adk_summary": _rollup(adk_runs),
        "baseline_summary": _rollup(base_runs),
        "rows": [r.model_dump() for r in rows],
    }
