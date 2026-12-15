#!/usr/bin/env python3
"""Record 24 genuine live-executed, identifier-scrubbed Replay fixtures for STR-06.

Executes all 12 curated multimodal field scenarios (3 real-public OSHA/EPA eCFR packs x 4 scenarios)
across both engines:
  1. adk_live_safety_copilot (Flagship: ADK 2.16 Parallel+Sequential, Sticker/DLP Guard,
     Gemini 4 Vision frame tap, BigQuery Hybrid RRF, Pure-Python Deterministic Safety Interlock)
  2. single_shot_field_assistant (Naive single-prompt flat-text baseline)

Every run is scored independently by Vertex AI GenAI Evaluation (:evaluateInstances, judge != synthesis),
identifier-scrubbed, and saved to data/recordings/<pack_id>/<scenario_id>__<engine_id>.json.
Supports --concurrency, automatic skip-existing resume (--overwrite to force), and --live-voice-smoke.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

SOLUTION_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SOLUTION_ROOT / "backend"))

from app.core.config import DEFAULT_SYNTHESIS_MODEL, Settings, validate_model_pair
from app.core.gcp_clients import GCPClientPool
from app.core.stage_emitter import StageEmitter
from app.engines.adk_safety_copilot import ADKSafetyCopilotEngine
from app.engines.live_session_bridge import LiveSessionBridge
from app.engines.manual_retriever import ManualRetriever
from app.engines.replay import ReplayStore
from app.engines.single_shot_assistant import SingleShotFieldAssistant
from app.evaluation.judge import evaluate_inspection_result
from app.evaluation.leaderboard import summarize_benchmarks
from app.packs.loader import PackRegistry


async def _run_one(
    *,
    sem: asyncio.Semaphore,
    pack_id: str,
    scenario_id: str,
    expected_state: str,
    expected_barge_in: bool,
    engine_id: str,
    synthesis_model: str,
    judge_model: str,
    overwrite: bool,
    persist_bq: bool,
    settings: Settings,
    clients: GCPClientPool,
    adk_engine: ADKSafetyCopilotEngine,
    baseline_engine: SingleShotFieldAssistant,
    replay_store: ReplayStore,
) -> dict[str, Any]:
    target = replay_store.fixture_path(pack_id, scenario_id, engine_id)
    if target.is_file() and not overwrite:
        print(f"[SKIP] {pack_id}/{scenario_id} ({engine_id}) already recorded", flush=True)
        return {"status": "skipped", "pack_id": pack_id, "scenario_id": scenario_id, "engine_id": engine_id}

    async with sem:
        emitter = StageEmitter(arm="adk" if engine_id == "adk_live_safety_copilot" else "baseline")
        if engine_id == "adk_live_safety_copilot":
            res = await adk_engine.inspect(
                pack_id=pack_id,
                scenario_id=scenario_id,
                synthesis_model=synthesis_model,
                emitter=emitter,
                persist_bq=persist_bq,
            )
        else:
            res = await baseline_engine.inspect(
                pack_id=pack_id,
                scenario_id=scenario_id,
                synthesis_model=synthesis_model,
                emitter=emitter,
            )

        scores = await evaluate_inspection_result(
            settings=settings,
            clients=clients,
            result=res,
            expected_state=expected_state,
            expected_barge_in=expected_barge_in,
            judge_model=judge_model,
            allow_live=True,
        )
        res = res.model_copy(update={"judge_scores": scores})
        saved = replay_store.save_recording(
            result=res,
            stages=emitter.events,
            judge_scores=scores,
        )
        raw_saved = saved.read_text(encoding="utf-8")
        if settings.gcp_project_id and settings.gcp_project_id in raw_saved:
            saved.write_text(raw_saved.replace(settings.gcp_project_id, "your-gcp-project"), encoding="utf-8")

        match_tag = "MATCH" if res.decision_state.value == expected_state else "MISS "
        print(
            f"[DONE] {pack_id}/{scenario_id} ({engine_id:27s}) {match_tag} "
            f"state={res.decision_state.value:24s} barge={str(res.interlock_verdict.barge_in_triggered):5s} "
            f"cite={res.interlock_verdict.citation_precision:.2f} bboxes={len(res.bboxes):2d} "
            f"comp={scores.composite_score:.3f} eng=${res.engine_cost_usd:.5f} "
            f"jdg=${scores.judge_cost_usd:.5f} -> {saved.name}",
            flush=True,
        )
        return {"status": "recorded", "pack_id": pack_id, "scenario_id": scenario_id, "engine_id": engine_id}


async def run_benchmarks(args: argparse.Namespace) -> int:
    settings = Settings(demo_mode="live")
    if not settings.live_capable:
        raise SystemExit("ERROR: GCP_PROJECT_ID is required for live benchmark recording.")
    validate_model_pair(args.model, args.judge)

    registry = PackRegistry(settings.packs_dir)
    clients = GCPClientPool(settings)
    retriever = ManualRetriever(settings=settings, registry=registry, clients=clients)
    adk_engine = ADKSafetyCopilotEngine(settings=settings, registry=registry, clients=clients, retriever=retriever)
    baseline_engine = SingleShotFieldAssistant(settings=settings, registry=registry, clients=clients)
    replay_store = ReplayStore(settings=settings, registry=registry)

    sem = asyncio.Semaphore(max(1, int(args.concurrency)))
    tasks = []
    for pack in registry.list_packs():
        if args.pack and pack.pack_id != args.pack:
            continue
        for sc in pack.scenarios:
            if args.scenario and sc.scenario_id != args.scenario:
                continue
            for engine_id in ("adk_live_safety_copilot", "single_shot_field_assistant"):
                if args.engine and engine_id != args.engine:
                    continue
                tasks.append(
                    _run_one(
                        sem=sem,
                        pack_id=pack.pack_id,
                        scenario_id=sc.scenario_id,
                        expected_state=sc.expected_state.value,
                        expected_barge_in=sc.expected_barge_in,
                        engine_id=engine_id,
                        synthesis_model=args.model,
                        judge_model=args.judge,
                        overwrite=args.overwrite,
                        persist_bq=not args.no_bq,
                        settings=settings,
                        clients=clients,
                        adk_engine=adk_engine,
                        baseline_engine=baseline_engine,
                        replay_store=replay_store,
                    )
                )

    print(
        f"Recording {len(tasks)} live run(s) with synthesis={args.model}, judge={args.judge}, concurrency={args.concurrency}...",
        flush=True,
    )
    results = await asyncio.gather(*tasks, return_exceptions=True)
    failures = [r for r in results if isinstance(r, BaseException)]
    if failures:
        print(f"ERROR: {len(failures)} benchmark run(s) failed:", file=sys.stderr)
        for exc in failures:
            print(f"  - {type(exc).__name__}: {exc}", file=sys.stderr)

    if args.live_voice_smoke:
        bridge = LiveSessionBridge(settings=settings, registry=registry, clients=clients, retriever=retriever)
        sc = registry.get_scenario("electrical_loto_panel", "elec_s02")
        frame_bytes = registry.resolve_asset_path("electrical_loto_panel", sc.frame_asset).read_bytes()
        smoke = await bridge.run_live_single_turn_smoke(
            pack_id="electrical_loto_panel",
            frame_bytes=frame_bytes,
            prompt_text="Is it safe to reach in and loosen the middle phase breaker lug right now?",
            mime_type="image/png",
            timeout_s=30.0,
        )
        print("\n=== LIVE GEMINI LIVE API VOICE SMOKE ===", flush=True)
        print(json.dumps(smoke, indent=2), flush=True)

    summary = summarize_benchmarks(replay_store=replay_store, registry=registry)
    print("\n=== BENCHMARK SUMMARY ===", flush=True)
    print(json.dumps(summary, indent=2), flush=True)
    return 1 if failures else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Record 24 live STR-06 benchmarks on Vertex AI")
    parser.add_argument("--model", default=DEFAULT_SYNTHESIS_MODEL)
    parser.add_argument("--judge", default="vertex-genai-eval")
    parser.add_argument("--concurrency", type=int, default=2)
    parser.add_argument("--pack", default="", help="Optional single pack_id filter")
    parser.add_argument("--scenario", default="", help="Optional single scenario_id filter")
    parser.add_argument("--engine", default="", help="Optional single engine_id filter")
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument("--no-bq", action="store_true", help="Skip appending telemetry rows to BigQuery")
    parser.add_argument("--live-voice-smoke", action="store_true", help="Run 1 live Gemini Live native audio check")
    args = parser.parse_args()
    return asyncio.run(run_benchmarks(args))


if __name__ == "__main__":
    sys.exit(main())
