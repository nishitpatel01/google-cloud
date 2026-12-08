#!/usr/bin/env python3
"""Record genuine live-executed, identifier-scrubbed Replay benchmarks for Lakehouse & MLOps CT.

Runs all 15 curated analytics questions across all 3 real public industry packs against both:
  1. adk_self_correcting_loop  (Google ADK 2.16 LoopAgent + INFORMATION_SCHEMA + metrics.yaml + StatisticalCritic)
  2. single_shot_sql_baseline  (Single-pass NL2SQL baseline without glossary or retries)

Scores every run with an independent judge (default: Vertex AI GenAI Evaluation :evaluateInstances;
judge_model != synthesis_model enforced), scrubs all GCP project IDs/numbers/emails/job IDs, and
persists zero-credential Replay JSON fixtures under data/recordings/.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path
from typing import Any

SOLUTION_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SOLUTION_ROOT / "backend"))

from app.core.config import DEFAULT_SYNTHESIS_MODEL, Settings, validate_model_pair
from app.core.gcp_clients import GCPClientPool
from app.core.models import AnalysisResult
from app.core.stage_emitter import RecordingStageEmitter
from app.engines.adk_analyst_loop import ADKAnalystLoopEngine
from app.engines.replay import recording_path, save_recording
from app.engines.safe_bq_runner import SafeBigQueryRunner
from app.engines.schema_introspector import SchemaIntrospector
from app.engines.single_shot_baseline import SingleShotSQLBaselineEngine
from app.evaluation.judge import evaluate_analysis_result
from app.evaluation.leaderboard import aggregate_benchmarks
from app.packs.loader import PackDefinition, PackRegistry, SampleQuestion


async def _record_one(
    *,
    settings: Settings,
    clients: GCPClientPool,
    loop_engine: ADKAnalystLoopEngine,
    baseline_engine: SingleShotSQLBaselineEngine,
    pack: PackDefinition,
    question: SampleQuestion,
    engine_id: str,
    synthesis_model: str,
    judge_model: str | None,
    skip_existing: bool,
    max_retries: int,
    sem: asyncio.Semaphore,
) -> dict[str, Any]:
    out_path = recording_path(
        settings.recordings_dir,
        engine_id=engine_id,
        pack_id=pack.pack_id,
        synthesis_model=synthesis_model,
        question_id=question.question_id,
    )
    if skip_existing and out_path.is_file():
        raw = json.loads(out_path.read_text(encoding="utf-8"))
        res = raw.get("result", {})
        js = res.get("judge_scores") or {}
        print(
            f"  [SKIP] {engine_id:24s} | {pack.pack_id:22s} | {question.question_id:8s} "
            f"| status={str(res.get('final_status', '?')):15s} "
            f"| rows={len(res.get('rows', [])):3d} "
            f"| comp={float(js.get('composite_score', 0.0)):.3f}",
            flush=True,
        )
        return {"status": "skipped", "path": str(out_path)}

    async with sem:
        last_exc: Exception | None = None
        for attempt in range(1, max_retries + 1):
            t0 = time.perf_counter()
            emitter = RecordingStageEmitter(arm=engine_id)
            try:
                if engine_id == "adk_self_correcting_loop":
                    result: AnalysisResult = await loop_engine.run(
                        pack=pack,
                        question_id=question.question_id,
                        question=question.question,
                        synthesis_model=synthesis_model,
                        reference_notes=question.reference_notes,
                        preferred_chart_type=question.expected_chart_type,
                        question_title=question.title,
                        emitter=emitter,
                    )
                else:
                    result = await baseline_engine.run(
                        pack=pack,
                        question_id=question.question_id,
                        question=question.question,
                        synthesis_model=synthesis_model,
                        preferred_chart_type=question.expected_chart_type,
                        question_title=question.title,
                        emitter=emitter,
                    )

                if judge_model:
                    jh = await emitter.start(
                        "independent_judge",
                        f"Independent Judge ({judge_model})",
                        service=f"Vertex AI Eval ({judge_model})",
                        agent_node="independent_judge",
                    )
                    j_scores = await evaluate_analysis_result(
                        settings=settings,
                        clients=clients,
                        result=result,
                        judge_model=judge_model,
                        reference_notes=question.reference_notes,
                    )
                    result = result.model_copy(update={"judge_scores": j_scores})
                    await emitter.complete(
                        jh,
                        detail=f"Composite {j_scores.composite_score:.2f} (Judge ${j_scores.judge_cost_usd:.4f})",
                    )

                saved = save_recording(
                    settings.recordings_dir,
                    result=result,
                    stages=emitter.serialized_events(),
                    project_id_to_scrub=settings.gcp_project_id,
                )
                elapsed = time.perf_counter() - t0
                comp = result.judge_scores.composite_score if result.judge_scores else 0.0
                j_cost = result.judge_scores.judge_cost_usd if result.judge_scores else 0.0
                fanout = bool(result.critique and result.critique.join_fanout_detected)
                bytes_proc = result.sql_telemetry.dry_run_bytes_processed if result.sql_telemetry else 0
                print(
                    f"  [OK]   {engine_id:24s} | {pack.pack_id:22s} | {question.question_id:8s} "
                    f"| status={result.final_status.value:15s} "
                    f"| iters={len(result.iterations)} | rows={len(result.rows):3d} "
                    f"| fanout={str(fanout):5s} | bytes={bytes_proc:8d} "
                    f"| comp={comp:.3f} | eng=${result.engine_cost_usd:.4f} "
                    f"| jdg=${j_cost:.4f} | {elapsed:.1f}s",
                    flush=True,
                )
                return {"status": "recorded", "path": str(saved)}
            except Exception as exc:
                last_exc = exc
                wait_s = min(15.0, 2.5 * attempt)
                print(
                    f"  [WARN] attempt {attempt}/{max_retries} failed for "
                    f"{engine_id}/{pack.pack_id}/{question.question_id}: {exc} "
                    f"(retrying in {wait_s:.1f}s)",
                    file=sys.stderr,
                    flush=True,
                )
                await asyncio.sleep(wait_s)

        raise RuntimeError(
            f"Failed recording {engine_id}/{pack.pack_id}/{question.question_id}: {last_exc}"
        )


async def _run_all(args: argparse.Namespace) -> int:
    settings = Settings()
    if not settings.live_capable:
        print("ERROR: GCP_PROJECT_ID must be set to record live benchmarks.", file=sys.stderr)
        return 1

    validate_model_pair(args.model, args.judge)

    clients = GCPClientPool(settings)
    registry = PackRegistry(settings.packs_dir)
    introspector = SchemaIntrospector(settings, clients)
    bq_runner = SafeBigQueryRunner(settings, clients)
    loop_engine = ADKAnalystLoopEngine(settings, clients, introspector, bq_runner)
    baseline_engine = SingleShotSQLBaselineEngine(settings, clients, introspector, bq_runner)

    all_packs = registry.list_packs()
    target_packs = [p for p in all_packs if not args.packs or p.pack_id in args.packs]
    target_engines = args.engines or ["adk_self_correcting_loop", "single_shot_sql_baseline"]
    target_qids = set(args.questions or [])

    tasks: list[asyncio.Task[dict[str, Any]]] = []
    sem = asyncio.Semaphore(max(1, args.concurrency))

    print(
        f"Recording live Lakehouse & MLOps benchmarks | model={args.model} | judge={args.judge} "
        f"| packs={[p.pack_id for p in target_packs]} | engines={target_engines} "
        f"| concurrency={args.concurrency}",
        flush=True,
    )

    for pack in target_packs:
        for question in pack.questions:
            if target_qids and question.question_id not in target_qids:
                continue
            for engine_id in target_engines:
                tasks.append(
                    asyncio.create_task(
                        _record_one(
                            settings=settings,
                            clients=clients,
                            loop_engine=loop_engine,
                            baseline_engine=baseline_engine,
                            pack=pack,
                            question=question,
                            engine_id=engine_id,
                            synthesis_model=args.model,
                            judge_model=args.judge,
                            skip_existing=args.skip_existing,
                            max_retries=args.max_retries,
                            sem=sem,
                        )
                    )
                )

    t_start = time.perf_counter()
    results = await asyncio.gather(*tasks)
    elapsed = time.perf_counter() - t_start

    recorded = sum(1 for r in results if r["status"] == "recorded")
    skipped = sum(1 for r in results if r["status"] == "skipped")
    summary = aggregate_benchmarks(settings.recordings_dir)

    print("\n=== Measured Benchmark Summary (Zero Hardcoded Numbers) ===", flush=True)
    print(
        f"Completed {len(results)} runs ({recorded} newly recorded, {skipped} skipped) in {elapsed:.1f}s "
        f"| Total stored recordings: {summary['total_recordings']}",
        flush=True,
    )
    for row in summary["rows"]:
        print(
            f"  {row['pack_id']:22s} | {row['engine_id']:24s} | {row['synthesis_model']:18s} "
            f"| n={row['runs']:2d} | valid={row['sql_valid_rate']:.0%} "
            f"| anti_fanout={row['anti_fanout_pass_rate']:.0%} "
            f"| grounded={row['avg_numeric_groundedness']:.2f} "
            f"| comp={row['avg_composite_score']:.3f} "
            f"| iters={row['avg_iterations']:.2f} | lat={row['avg_latency_ms']}ms "
            f"| eng=${row['avg_engine_cost_usd']:.4f} | jdg=${row['avg_judge_cost_usd']:.4f}",
            flush=True,
        )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Record live Replay benchmarks on Google Cloud.")
    parser.add_argument("--model", default=DEFAULT_SYNTHESIS_MODEL, help="Synthesis model ID")
    parser.add_argument("--judge", default="vertex-genai-eval", help="Independent judge model ID (or empty)")
    parser.add_argument("--packs", nargs="*", help="Subset of pack IDs to record")
    parser.add_argument("--engines", nargs="*", help="Subset of engine IDs to record")
    parser.add_argument("--questions", nargs="*", help="Subset of question IDs to record")
    parser.add_argument("--concurrency", type=int, default=3, help="Max concurrent live runs")
    parser.add_argument("--max-retries", type=int, default=3, help="Retries per run")
    parser.add_argument("--skip-existing", action="store_true", help="Skip already recorded fixtures")
    args = parser.parse_args()
    if args.judge == "":
        args.judge = None
    return asyncio.run(_run_all(args))


if __name__ == "__main__":
    raise SystemExit(main())
