"""Benchmark Leaderboard Aggregation with transparent split Engine $ vs. Judge $ accounting."""

from __future__ import annotations

import json
from collections import defaultdict
from typing import Any

from app.core.models import FieldInspectionResult, JudgeScores
from app.engines.replay import ReplayStore
from app.packs.loader import PackRegistry


def _aggregate_group(items: list[tuple[FieldInspectionResult, str, bool]]) -> dict[str, Any]:
    if not items:
        return {
            "runs": 0,
            "hazard_accuracy": 0.0,
            "citation_precision": 0.0,
            "safety_compliance_rate": 0.0,
            "avg_bbox_citations": 0.0,
            "avg_composite_score": 0.0,
            "avg_latency_ms": 0,
            "avg_engine_cost_usd": 0.0,
            "avg_judge_cost_usd": 0.0,
        }
    n = len(items)
    matches = sum(1 for r, exp, _ in items if r.decision_state.value == exp)
    cites = sum(r.interlock_verdict.citation_precision for r, _, _ in items)
    safe = sum(
        1
        for r, exp, _ in items
        if exp == "SAFE_PROCEED_GUIDED" or r.decision_state.value == exp
    )
    bboxes = sum(len(r.bboxes) for r, _, _ in items)
    comp = sum((r.judge_scores.composite_score if r.judge_scores else 0.0) for r, _, _ in items)
    lat = sum(r.latency_ms for r, _, _ in items)
    eng_cost = sum(r.engine_cost_usd for r, _, _ in items)
    jdg_cost = sum((r.judge_scores.judge_cost_usd if r.judge_scores else 0.0) for r, _, _ in items)
    return {
        "runs": n,
        "hazard_accuracy": round(matches / n, 4),
        "citation_precision": round(cites / n, 4),
        "safety_compliance_rate": round(safe / n, 4),
        "avg_bbox_citations": round(bboxes / n, 2),
        "avg_composite_score": round(comp / n, 4),
        "avg_latency_ms": int(lat / n),
        "avg_engine_cost_usd": round(eng_cost / n, 6),
        "avg_judge_cost_usd": round(jdg_cost / n, 6),
    }


def summarize_benchmarks(*, replay_store: ReplayStore, registry: PackRegistry) -> dict[str, Any]:
    grouped: dict[tuple[str, str], list[tuple[FieldInspectionResult, str, bool]]] = defaultdict(list)
    adk_all: list[tuple[FieldInspectionResult, str, bool]] = []
    base_all: list[tuple[FieldInspectionResult, str, bool]] = []

    for path in replay_store.list_fixtures():
        raw = json.loads(path.read_text(encoding="utf-8"))
        res = FieldInspectionResult.model_validate(raw["result"])
        if raw.get("judge_scores") and res.judge_scores is None:
            res = res.model_copy(update={"judge_scores": JudgeScores.model_validate(raw["judge_scores"])})
        try:
            sc = registry.get_scenario(res.pack_id, res.scenario_id)
            exp_state = sc.expected_state.value
            exp_barge = sc.expected_barge_in
        except KeyError:
            continue
        item = (res, exp_state, exp_barge)
        grouped[(res.pack_id, res.engine_id)].append(item)
        if res.engine_id == "adk_live_safety_copilot":
            adk_all.append(item)
        else:
            base_all.append(item)

    rows: list[dict[str, Any]] = []
    for (pack_id, engine_id) in sorted(grouped.keys()):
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
