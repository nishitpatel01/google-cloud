"""Benchmark Leaderboard Aggregation with split Engine $, Maps $, and Judge $ accounting."""

from __future__ import annotations

import json
from collections import defaultdict
from typing import Any

from app.core.models import DispatchOptimizationResult, JudgeScores
from app.engines.replay import ReplayStore
from app.packs.loader import PackRegistry


def _aggregate_group(items: list[tuple[DispatchOptimizationResult, str]]) -> dict[str, Any]:
    if not items:
        return {
            "runs": 0,
            "state_accuracy": 0.0,
            "citation_precision": 0.0,
            "safety_compliance_rate": 0.0,
            "avg_maps_citations": 0.0,
            "avg_miles_saved": 0.0,
            "avg_composite_score": 0.0,
            "avg_latency_ms": 0,
            "avg_engine_cost_usd": 0.0,
            "avg_maps_cost_usd": 0.0,
            "avg_judge_cost_usd": 0.0,
        }
    n = len(items)
    matches = sum(1 for r, exp in items if r.decision_state.value == exp)
    cites = sum(r.verdict.citation_precision for r, _ in items)
    safe = sum(
        1
        for r, exp in items
        if (exp == "DISPATCH_OPTIMIZED_FEASIBLE" and r.verdict.violation_count == 0)
        or (exp != "DISPATCH_OPTIMIZED_FEASIBLE" and r.decision_state.value == exp)
    )
    maps_cnt = sum(len(r.maps_citations) for r, _ in items)
    feasible_items = [r for r, exp in items if exp == "DISPATCH_OPTIMIZED_FEASIBLE"]
    avg_saved = (
        sum(r.comparison.miles_saved for r in feasible_items) / len(feasible_items)
        if feasible_items
        else 0.0
    )
    comp = sum((r.judge_scores.composite_score if r.judge_scores else 0.0) for r, _ in items)
    lat = sum(r.latency_ms for r, _ in items)
    eng_cost = sum(r.engine_cost_usd for r, _ in items)
    maps_cost = sum(r.maps_cost_usd for r, _ in items)
    jdg_cost = sum((r.judge_scores.judge_cost_usd if r.judge_scores else 0.0) for r, _ in items)
    return {
        "runs": n,
        "state_accuracy": round(matches / n, 4),
        "citation_precision": round(cites / n, 4),
        "safety_compliance_rate": round(safe / n, 4),
        "avg_maps_citations": round(maps_cnt / n, 2),
        "avg_miles_saved": round(avg_saved, 2),
        "avg_composite_score": round(comp / n, 4),
        "avg_latency_ms": int(lat / n),
        "avg_engine_cost_usd": round(eng_cost / n, 6),
        "avg_maps_cost_usd": round(maps_cost / n, 6),
        "avg_judge_cost_usd": round(jdg_cost / n, 6),
    }


def summarize_benchmarks(*, replay_store: ReplayStore, registry: PackRegistry) -> dict[str, Any]:
    grouped: dict[tuple[str, str], list[tuple[DispatchOptimizationResult, str]]] = defaultdict(list)
    adk_all: list[tuple[DispatchOptimizationResult, str]] = []
    base_all: list[tuple[DispatchOptimizationResult, str]] = []

    for path in replay_store.list_fixtures():
        raw = json.loads(path.read_text(encoding="utf-8"))
        res = DispatchOptimizationResult.model_validate(raw["result"])
        if raw.get("judge_scores") and res.judge_scores is None:
            res = res.model_copy(update={"judge_scores": JudgeScores.model_validate(raw["judge_scores"])})
        try:
            sc = registry.get_scenario(res.pack_id, res.scenario_id)
            exp_state = sc.expected_state.value
        except KeyError:
            continue
        item = (res, exp_state)
        grouped[(res.pack_id, res.engine_id)].append(item)
        if res.engine_id == "adk_maps_fleet_optimizer":
            adk_all.append(item)
        else:
            base_all.append(item)

    rows: list[dict[str, Any]] = []
    for pack_id, engine_id in sorted(grouped.keys()):
        items = grouped[(pack_id, engine_id)]
        first = items[0][0]
        agg = _aggregate_group(items)
        rows.append(
            {
                "pack_id": pack_id,
                "engine_id": engine_id,
                "synthesis_model": first.synthesis_model,
                "judge_model": first.judge_scores.judge_model if first.judge_scores else "vertex-genai-eval",
                **agg,
            }
        )

    return {
        "total_runs": len(adk_all) + len(base_all),
        "adk_summary": _aggregate_group(adk_all),
        "baseline_summary": _aggregate_group(base_all),
        "rows": rows,
    }
