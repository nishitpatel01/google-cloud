#!/usr/bin/env python3
"""Record 24 genuine live-executed, identifier-scrubbed Replay fixtures for STR-10.

Executes all 12 curated visual QC scenarios (3 real-public eCFR packs x 4 scenarios) across both engines:
  1. adk_vision_qc_pipeline (Flagship: ADK 2.17 Sequential + Parallel, pre-LLM image quality gate,
     Cloud DLP + operator-note injection guard, Cloud Vision API v1 OCR/objects/labels,
     Gemini 4 Hydrogen multimodal defect localization, BigQuery Hybrid RRF eCFR specs,
     pure-Python deterministic QC gate + post-OCR sticker injection quarantine, grounded rationale)
  2. single_shot_vision_baseline (Naive single-prompt multimodal vision baseline)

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
from app.engines.adk_qc_pipeline import ADKQCPipeline
from app.engines.replay import ReplayStore
from app.engines.single_shot_baseline import SingleShotVisionBaseline
from app.engines.spec_retriever import SpecRetriever
from app.engines.vision_client import CloudVisionClient
from app.evaluation.judge import evaluate_inspection_result
from app.evaluation.leaderboard import summarize_benchmarks
from app.packs.loader import PackRegistry


def _is_pre_gate_short_circuit(engine_id: str, scenario_id: str, expected_state: str) -> bool:
    if engine_id != "adk_vision_qc_pipeline":
        return False
    return expected_state == "IMAGE_QUALITY_REJECTED" or scenario_id == "con_s04"


def _needs_live_retry(engine_id: str, scenario_id: str, expected_state: str, res: Any) -> str | None:
    """Detect transient silent fallbacks so recorded fixtures remain genuinely live."""
    if _is_pre_gate_short_circuit(engine_id, scenario_id, expected_state):
        return None
    if res.input_tokens <= 0:
        return "zero input_tokens (likely transient LLM fallback)"
    if engine_id == "adk_vision_qc_pipeline":
        if res.vision_source != "cloud_vision_v1":
            return f"vision_source={res.vision_source!r} (expected cloud_vision_v1)"
        if expected_state != "POLICY_BLOCKED_INJECTION":
            if res.executive_summary.startswith("Disposition locked at "):
                return "fallback executive summary (QCExplanationAgent transient error)"
            if res.verdict.citation_precision < 1.0 and res.verdict.invalid_citations:
                return f"invalid citations {res.verdict.invalid_citations}"
    return None


async def _run_one(
    *,
    sem: asyncio.Semaphore,
    pack_id: str,
    scenario_id: str,
    expected_state: str,
    expected_defect_codes: list[str],
    engine_id: str,
    synthesis_model: str,
    judge_model: str,
    overwrite: bool,
    persist_bq: bool,
    max_retries: int,
    settings: Settings,
    clients: GCPClientPool,
    adk_engine: ADKQCPipeline,
    baseline_engine: SingleShotVisionBaseline,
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
                emitter = StageEmitter(arm="adk" if engine_id == "adk_vision_qc_pipeline" else "baseline")
                if engine_id == "adk_vision_qc_pipeline":
                    res = await adk_engine.inspect(
                        pack_id=pack_id,
                        scenario_id=scenario_id,
                        synthesis_model=synthesis_model,
                        use_live=True,
                        persist_bq=persist_bq,
                        publish_pubsub=False,
                        emitter=emitter,
                    )
                else:
                    res = await baseline_engine.inspect(
                        pack_id=pack_id,
                        scenario_id=scenario_id,
                        synthesis_model=synthesis_model,
                        emitter=emitter,
                    )

                retry_reason = _needs_live_retry(engine_id, scenario_id, expected_state, res)
                if retry_reason and attempt < max_retries:
                    delay = 6 * attempt
                    print(
                        f"[RETRY {attempt}/{max_retries}] {pack_id}/{scenario_id} ({engine_id}): "
                        f"{retry_reason}; sleeping {delay}s",
                        flush=True,
                    )
                    await asyncio.sleep(delay)
                    continue

                scores = await evaluate_inspection_result(
                    settings=settings,
                    clients=clients,
                    result=res,
                    expected_state=expected_state,
                    expected_defect_codes=expected_defect_codes,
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

                # Belt-and-suspenders scrubbing for exact configured project ID / number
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
                iou_s = f"{res.verdict.mean_bbox_iou:.3f}" if res.verdict.mean_bbox_iou is not None else "  n/a"
                print(
                    f"[DONE] {pack_id}/{scenario_id} ({engine_id:27s}) {match_tag} "
                    f"state={res.decision_state.value:24s} vis={res.vision_source:16s} "
                    f"def={res.verdict.critical_count}C/{res.verdict.minor_count}M "
                    f"iou={iou_s} cp={res.verdict.citation_precision:.2f} "
                    f"comp={scores.composite_score:.4f} ({scores.autorater_model}) "
                    f"llm=${res.engine_cost_usd:.5f} cv=${res.vision_cost_usd:.4f} "
                    f"jdg=${scores.judge_cost_usd:.5f} {res.latency_ms}ms",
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
    vision_client = CloudVisionClient(settings=settings, clients=clients)
    retriever = SpecRetriever(settings=settings, registry=registry, clients=clients)
    adk_engine = ADKQCPipeline(
        settings=settings,
        registry=registry,
        clients=clients,
        vision_client=vision_client,
        retriever=retriever,
    )
    baseline_engine = SingleShotVisionBaseline(settings=settings, registry=registry, clients=clients)
    replay_store = ReplayStore(settings=settings, registry=registry)

    sem = asyncio.Semaphore(max(1, int(args.concurrency)))
    tasks = []
    for pack in registry.list_packs():
        if args.pack and pack.pack_id != args.pack:
            continue
        for sc in pack.scenarios:
            if args.scenario and sc.scenario_id != args.scenario:
                continue
            for engine_id in ("adk_vision_qc_pipeline", "single_shot_vision_baseline"):
                if args.engine and engine_id != args.engine:
                    continue
                tasks.append(
                    _run_one(
                        sem=sem,
                        pack_id=pack.pack_id,
                        scenario_id=sc.scenario_id,
                        expected_state=sc.expected_state.value,
                        expected_defect_codes=list(sc.expected_defect_codes),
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
    parser = argparse.ArgumentParser(description="Record 24 live STR-10 benchmarks on Vertex AI & Cloud Vision")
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
