#!/usr/bin/env python3
"""Record 32 genuine live-executed, identifier-scrubbed Replay fixtures for ACC-01.

Executes all 16 curated multimodal cases (4 real-public eCFR packs x 4 cases) across both engines:
  1. adk_multimodal_adjudicator (Flagship: ADK 2.16 Parallel+Sequential, DocAI/PyMuPDF BBox,
     Gemini 4 Vision photo cross-check, BigQuery Hybrid RRF, Cloud DLP, Python Policy Gate)
  2. single_shot_packet_reviewer (Naive single-prompt flat-text baseline)

Every run is scored independently by Vertex AI GenAI Evaluation (:evaluateInstances, judge != synthesis),
identifier-scrubbed, and saved to data/recordings/<pack_id>/<case_id>__<engine_id>.json.
Supports --concurrency and automatic skip-existing resume (--overwrite to force).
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

from app.core.config import DEFAULT_SYNTHESIS_MODEL, Settings
from app.core.gcp_clients import GCPClientPool
from app.core.stage_emitter import RecordingStageEmitter
from app.engines.adk_adjudicator import ADKMultimodalAdjudicator
from app.engines.replay import ReplayStore
from app.engines.single_shot_reviewer import SingleShotPacketReviewer
from app.evaluation.judge import evaluate_adjudication_result
from app.evaluation.leaderboard import summarize_benchmarks
from app.packs.loader import PackRegistry


async def _run_one(
    *,
    sem: asyncio.Semaphore,
    pack_id: str,
    case_id: str,
    expected_state: str,
    reference_notes: str,
    engine_id: str,
    synthesis_model: str,
    judge_model: str,
    overwrite: bool,
    settings: Settings,
    clients: GCPClientPool,
    adk_engine: ADKMultimodalAdjudicator,
    baseline_engine: SingleShotPacketReviewer,
    replay_store: ReplayStore,
) -> dict[str, Any]:
    target = replay_store.fixture_path(pack_id, case_id, engine_id)
    if target.is_file() and not overwrite:
        print(f"[SKIP] {pack_id}/{case_id} ({engine_id}) already recorded")
        return {"status": "skipped", "pack_id": pack_id, "case_id": case_id, "engine_id": engine_id}

    async with sem:
        emitter = RecordingStageEmitter(arm="adk" if engine_id == "adk_multimodal_adjudicator" else "baseline")
        if engine_id == "adk_multimodal_adjudicator":
            res = await adk_engine.adjudicate(
                pack_id=pack_id,
                case_id=case_id,
                synthesis_model=synthesis_model,
                emitter=emitter,
            )
        else:
            res = await baseline_engine.adjudicate(
                pack_id=pack_id,
                case_id=case_id,
                synthesis_model=synthesis_model,
                emitter=emitter,
            )

        res = res.model_copy(update={"expected_state": expected_state})
        scores = await evaluate_adjudication_result(
            settings=settings,
            clients=clients,
            result=res,
            judge_model=judge_model,
            expected_state=expected_state,
            reference_notes=reference_notes,
        )
        res = res.model_copy(update={"judge_scores": scores})
        saved = replay_store.save_fixture(
            result=res,
            stages=emitter.serialized_events(),
            judge_scores=scores.model_dump(),
        )
        match_tag = "MATCH" if res.decision_state.value == expected_state else "MISS "
        print(
            f"[DONE] {pack_id}/{case_id} ({engine_id:27s}) {match_tag} "
            f"state={res.decision_state.value:24s} cite={res.policy_gate.citation_precision:.2f} "
            f"bboxes={len(res.bboxes):2d} comp={scores.composite_score:.3f} "
            f"eng=${res.engine_cost_usd:.5f} jdg=${scores.judge_cost_usd:.5f} -> {saved.name}",
            flush=True,
        )
        return {"status": "recorded", "pack_id": pack_id, "case_id": case_id, "engine_id": engine_id}


async def run_benchmarks(args: argparse.Namespace) -> int:
    settings = Settings(demo_mode="live")
    if not settings.live_capable:
        raise SystemExit("ERROR: GCP_PROJECT_ID is required for live benchmark recording.")

    registry = PackRegistry(settings.packs_dir)
    clients = GCPClientPool(settings)
    adk_engine = ADKMultimodalAdjudicator(settings=settings, registry=registry, clients=clients)
    baseline_engine = SingleShotPacketReviewer(settings=settings, registry=registry, clients=clients)
    replay_store = ReplayStore(settings=settings, registry=registry)

    sem = asyncio.Semaphore(max(1, int(args.concurrency)))
    tasks = []
    for pack in registry.list_packs():
        if args.pack and pack.pack_id != args.pack:
            continue
        for case in pack.cases:
            for engine_id in ("adk_multimodal_adjudicator", "single_shot_packet_reviewer"):
                tasks.append(
                    _run_one(
                        sem=sem,
                        pack_id=pack.pack_id,
                        case_id=case.case_id,
                        expected_state=case.expected_state,
                        reference_notes=case.reference_notes,
                        engine_id=engine_id,
                        synthesis_model=args.model,
                        judge_model=args.judge,
                        overwrite=args.overwrite,
                        settings=settings,
                        clients=clients,
                        adk_engine=adk_engine,
                        baseline_engine=baseline_engine,
                        replay_store=replay_store,
                    )
                )

    results = await asyncio.gather(*tasks, return_exceptions=True)
    failures = [r for r in results if isinstance(r, BaseException)]
    if failures:
        print(f"ERROR: {len(failures)} benchmark runs failed:", file=sys.stderr)
        for exc in failures:
            print(f"  - {type(exc).__name__}: {exc}", file=sys.stderr)

    summary = summarize_benchmarks(replay_store=replay_store, registry=registry)
    print("\n=== BENCHMARK SUMMARY ===")
    print(json.dumps(summary, indent=2))
    return 1 if failures else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Record 32 live ACC-01 benchmarks on Vertex AI")
    parser.add_argument("--model", default=DEFAULT_SYNTHESIS_MODEL)
    parser.add_argument("--judge", default="vertex-genai-eval")
    parser.add_argument("--concurrency", type=int, default=2)
    parser.add_argument("--pack", default="", help="Optional single pack_id filter")
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args()
    return asyncio.run(run_benchmarks(args))


if __name__ == "__main__":
    sys.exit(main())
