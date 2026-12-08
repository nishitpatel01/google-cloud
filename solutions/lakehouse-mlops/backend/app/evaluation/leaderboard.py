"""Deterministic Evaluation Leaderboard aggregator over recorded JSON fixtures (zero hardcoding)."""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Any

from app.core.models import AnalysisResult, BenchmarkSummaryRow, LoopStatus
from app.engines.replay import list_all_recordings


def aggregate_benchmarks(recordings_dir: Path) -> dict[str, Any]:
    """Aggregate real recorded Replay fixtures by (pack_id, engine_id, synthesis_model, judge_model)."""
    records = list_all_recordings(recordings_dir)
    buckets: dict[tuple[str, str, str, str], list[AnalysisResult]] = defaultdict(list)

    for rec in records:
        judge_id = rec.judge_scores.judge_model if rec.judge_scores else "deterministic_critic"
        key = (rec.pack_id, rec.engine_id, rec.synthesis_model, judge_id)
        buckets[key].append(rec)

    rows: list[BenchmarkSummaryRow] = []
    for (pack_id, engine_id, synth_model, judge_id), items in sorted(buckets.items()):
        n = len(items)
        sql_valid = sum(1 for x in items if x.sql_telemetry is not None and len(x.rows) > 0) / n
        anti_fanout = (
            sum(
                1
                for x in items
                if x.final_status == LoopStatus.CRITIQUE_PASSED
                and (x.critique is None or not x.critique.join_fanout_detected)
            )
            / n
        )
        avg_grounded = (
            sum(
                x.judge_scores.numeric_groundedness
                if x.judge_scores
                else (x.critique.numeric_groundedness if x.critique else 0.0)
                for x in items
            )
            / n
        )
        avg_comp = (
            sum(
                x.judge_scores.composite_score
                if x.judge_scores
                else (1.0 if x.final_status == LoopStatus.CRITIQUE_PASSED else 0.0)
                for x in items
            )
            / n
        )
        avg_iters = sum(max(1, len(x.iterations)) for x in items) / n
        avg_lat = int(round(sum(x.total_latency_ms for x in items) / n))
        avg_bytes = int(
            round(
                sum(x.sql_telemetry.dry_run_bytes_processed if x.sql_telemetry else 0 for x in items)
                / n
            )
        )
        avg_eng_cost = sum(x.engine_cost_usd for x in items) / n
        avg_jdg_cost = (
            sum(x.judge_scores.judge_cost_usd if x.judge_scores else 0.0 for x in items) / n
        )

        rows.append(
            BenchmarkSummaryRow(
                pack_id=pack_id,
                engine_id=engine_id,
                synthesis_model=synth_model,
                judge_model=judge_id,
                runs=n,
                sql_valid_rate=round(sql_valid, 4),
                anti_fanout_pass_rate=round(anti_fanout, 4),
                avg_numeric_groundedness=round(avg_grounded, 4),
                avg_composite_score=round(avg_comp, 4),
                avg_iterations=round(avg_iters, 2),
                avg_latency_ms=avg_lat,
                avg_bytes_processed=avg_bytes,
                avg_engine_cost_usd=round(avg_eng_cost, 6),
                avg_judge_cost_usd=round(avg_jdg_cost, 6),
            )
        )

    return {
        "total_recordings": len(records),
        "rows": [r.model_dump() for r in rows],
    }
