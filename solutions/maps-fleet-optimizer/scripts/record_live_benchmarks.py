#!/usr/bin/env python3
"""Record 24 genuine live-executed, identifier-scrubbed Replay fixtures for STR-07.

Executes all 12 curated dispatch scenarios (3 real-public eCFR + Google Maps Platform
Places-grounded packs x 4 scenarios) across both engines:
  1. adk_maps_fleet_optimizer (Flagship: ADK 2.16 Sequential + Parallel, Cloud DLP +
     Dispatch Injection Guard, Vertex AI Maps Grounding, Routes API v2 traffic matrix,
     BigQuery Hybrid RRF, Pure-Python Deterministic Constraint Solver, Gemini 4 rationale)
  2. single_shot_route_planner (Naive single-prompt flat-text baseline)

Every run is scored independently by Vertex AI GenAI Evaluation (locations/global:evaluateInstances
with a Gemini 4 Neon/Argon autorater, judge != synthesis), identifier-scrubbed, and saved to
data/recordings/<pack_id>/<scenario_id>__<engine_id>.json.
Supports --concurrency, --max-retries, and automatic skip-existing resume (--overwrite to force).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

SOLUTION_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SOLUTION_ROOT / "backend"))

from app.core.config import DEFAULT_SYNTHESIS_MODEL, Settings, validate_model_pair
from app.core.gcp_clients import GCPClientPool
from app.core.stage_emitter import StageEmitter
from app.engines.adk_fleet_optimizer import ADKFleetOptimizer
from app.engines.maps_client import MapsGroundingClient
from app.engines.policy_retriever import PolicyRetriever
from app.engines.replay import ReplayStore
from app.engines.single_shot_planner import SingleShotRoutePlanner
from app.evaluation.judge import evaluate_dispatch_result
from app.evaluation.leaderboard import summarize_benchmarks
from app.packs.loader import PackRegistry


def _needs_live_retry(engine_id: str, expected_state: str, res: Any) -> str | None:
    """Detect transient silent fallbacks inside ADK/baseline agents so recordings stay genuinely live."""
    if engine_id == "adk_maps_fleet_optimizer" and expected_state == "POLICY_BLOCKED_INJECTION":
        return None
    if res.input_tokens <= 0:
        return "zero input_tokens (likely transient LLM fallback)"
    if engine_id == "adk_maps_fleet_optimizer" and res.executive_summary.startswith("Deterministic solver outcome:"):
        return "fallback executive summary (DispatchExplanationAgent transient error)"
    return None


async def _run_one(
    *,
    sem: asyncio.Semaphore,
    pack_id: str,
    scenario_id: str,
    expected_state: str,
    expected_violation_codes: list[str],
    engine_id: str,
    synthesis_model: str,
    judge_model: str,
    overwrite: bool,
    persist_bq: bool,
    max_retries: int,
    settings: Settings,
    clients: GCPClientPool,
    adk_engine: ADKFleetOptimizer,
    baseline_engine: SingleShotRoutePlanner,
    replay_store: ReplayStore,
) -> dict[str, Any]:
    target = replay_store.fixture_path(pack_id, scenario_id, engine_id)
    if target.is_file() and not overwrite:
        print(f"[SKIP] {pack_id}/{scenario_id} ({engine_id}) already recorded", flush=True)
        return {"status": "skipped", "pack_id": pack_id, "scenario_id": scenario_id, "engine_id": engine_id}

    async with sem:
        last_exc: Exception | None = None
        for attempt in range(1, max(1, max_retries) + 1):
            try:
                emitter = StageEmitter(arm="adk" if engine_id == "adk_maps_fleet_optimizer" else "baseline")
                if engine_id == "adk_maps_fleet_optimizer":
                    res = await adk_engine.optimize(
                        pack_id=pack_id,
                        scenario_id=scenario_id,
                        synthesis_model=synthesis_model,
                        use_live=True,
                        persist_bq=persist_bq,
                        emitter=emitter,
                    )
                else:
                    res = await baseline_engine.optimize(
                        pack_id=pack_id,
                        scenario_id=scenario_id,
                        synthesis_model=synthesis_model,
                        emitter=emitter,
                    )

                retry_reason = _needs_live_retry(engine_id, expected_state, res)
                if retry_reason and attempt < max_retries:
                    delay = 6 * attempt
                    print(
                        f"[RETRY {attempt}/{max_retries}] {pack_id}/{scenario_id} ({engine_id}): "
                        f"{retry_reason}; sleeping {delay}s",
                        flush=True,
                    )
                    await asyncio.sleep(delay)
                    continue

                scores = await evaluate_dispatch_result(
                    settings=settings,
                    clients=clients,
                    result=res,
                    expected_state=expected_state,
                    expected_violation_codes=expected_violation_codes,
                    judge_model=judge_model,
                    allow_live=True,
                )
                if judge_model == "vertex-genai-eval" and scores.mode != "vertex_genai_eval":
                    raise RuntimeError(f"Expected vertex_genai_eval mode, got {scores.mode!r}")

                res = res.model_copy(update={"judge_scores": scores})
                saved = replay_store.save_recording(
                    result=res,
                    stages=emitter.events,
                    judge_scores=scores,
                )

                # Extra belt-and-suspenders scrubbing for exact configured project ID
                raw_saved = saved.read_text(encoding="utf-8")
                updated = raw_saved
                if settings.gcp_project_id and settings.gcp_project_id in updated:
                    updated = updated.replace(settings.gcp_project_id, "your-gcp-project")
                proj_num = os.environ.get("GCP_PROJECT_NUMBER", "").strip()
                if proj_num and proj_num in updated:
                    updated = updated.replace(proj_num, "000000000000")
                if updated != raw_saved:
                    saved.write_text(updated, encoding="utf-8")

                match_tag = "MATCH" if res.decision_state.value == expected_state else "MISS "
                print(
                    f"[DONE] {pack_id}/{scenario_id} ({engine_id:25s}) {match_tag} "
                    f"state={res.decision_state.value:27s} maps={res.maps_source:20s} "
                    f"mat={res.matrix_source:15s} mc={len(res.maps_citations):2d} "
                    f"cp={res.verdict.citation_precision:.2f} viol={res.verdict.violation_count} "
                    f"saved={res.comparison.miles_saved:5.1f}mi comp={scores.composite_score:.4f} "
                    f"({scores.autorater_model}) eng=${res.engine_cost_usd:.5f} "
                    f"maps$={res.maps_cost_usd:.3f} jdg=${scores.judge_cost_usd:.5f} "
                    f"{res.latency_ms}ms -> {saved.name}",
                    flush=True,
                )
                return {"status": "recorded", "pack_id": pack_id, "scenario_id": scenario_id, "engine_id": engine_id}
            except Exception as exc:
                last_exc = exc
                if attempt < max_retries:
                    delay = 8 * attempt
                    print(
                        f"[RETRY {attempt}/{max_retries}] {pack_id}/{scenario_id} ({engine_id}) "
                        f"failed with {type(exc).__name__}: {exc}; sleeping {delay}s",
                        flush=True,
                    )
                    await asyncio.sleep(delay)
        raise RuntimeError(
            f"{pack_id}/{scenario_id} ({engine_id}) failed after {max_retries} attempt(s): {last_exc}"
        )


async def run_benchmarks(args: argparse.Namespace) -> int:
    settings = Settings(demo_mode="live")
    if not settings.live_capable:
        raise SystemExit("ERROR: GCP_PROJECT_ID is required for live benchmark recording.")
    validate_model_pair(args.model, args.judge)

    registry = PackRegistry(settings.packs_dir)
    clients = GCPClientPool(settings)
    maps_client = MapsGroundingClient(settings=settings, clients=clients)
    retriever = PolicyRetriever(settings=settings, registry=registry, clients=clients)
    adk_engine = ADKFleetOptimizer(
        settings=settings,
        registry=registry,
        clients=clients,
        maps_client=maps_client,
        retriever=retriever,
    )
    baseline_engine = SingleShotRoutePlanner(settings=settings, registry=registry, clients=clients)
    replay_store = ReplayStore(settings=settings, registry=registry)

    sem = asyncio.Semaphore(max(1, int(args.concurrency)))
    tasks = []
    for pack in registry.list_packs():
        if args.pack and pack.pack_id != args.pack:
            continue
        for sc in pack.scenarios:
            if args.scenario and sc.scenario_id != args.scenario:
                continue
            for engine_id in ("adk_maps_fleet_optimizer", "single_shot_route_planner"):
                if args.engine and engine_id != args.engine:
                    continue
                tasks.append(
                    _run_one(
                        sem=sem,
                        pack_id=pack.pack_id,
                        scenario_id=sc.scenario_id,
                        expected_state=sc.expected_state.value,
                        expected_violation_codes=list(sc.expected_violation_codes),
                        engine_id=engine_id,
                        synthesis_model=args.model,
                        judge_model=args.judge,
                        overwrite=args.overwrite,
                        persist_bq=not args.no_bq,
                        max_retries=args.max_retries,
                        settings=settings,
                        clients=clients,
                        adk_engine=adk_engine,
                        baseline_engine=baseline_engine,
                        replay_store=replay_store,
                    )
                )

    print(
        f"Recording {len(tasks)} live run(s) with synthesis={args.model}, judge={args.judge}, "
        f"concurrency={args.concurrency}, max_retries={args.max_retries}...",
        flush=True,
    )
    results = await asyncio.gather(*tasks, return_exceptions=True)
    failures = [r for r in results if isinstance(r, BaseException)]
    if failures:
        print(f"\nERROR: {len(failures)} benchmark run(s) failed:", file=sys.stderr)
        for exc in failures:
            print(f"  - {type(exc).__name__}: {exc}", file=sys.stderr)

    summary = summarize_benchmarks(replay_store=replay_store, registry=registry)
    print("\n=== BENCHMARK SUMMARY ===", flush=True)
    print(json.dumps(summary, indent=2), flush=True)
    return 1 if failures else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Record 24 live STR-07 benchmarks on Vertex AI & Google Maps Platform")
    parser.add_argument("--model", default=DEFAULT_SYNTHESIS_MODEL)
    parser.add_argument("--judge", default="vertex-genai-eval")
    parser.add_argument("--concurrency", type=int, default=2)
    parser.add_argument("--max-retries", type=int, default=3)
    parser.add_argument("--pack", default="", help="Optional single pack_id filter")
    parser.add_argument("--scenario", default="", help="Optional single scenario_id filter")
    parser.add_argument("--engine", default="", help="Optional single engine_id filter")
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument("--no-bq", action="store_true", help="Skip appending telemetry rows to BigQuery")
    args = parser.parse_args()
    return asyncio.run(run_benchmarks(args))


if __name__ == "__main__":
    sys.exit(main())
