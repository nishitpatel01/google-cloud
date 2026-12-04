#!/usr/bin/env python3
"""Record live-executed, identifier-scrubbed Replay benchmark fixtures for ACC-04.

Runs all curated incidents across all 3 industry packs against both:
  1. adk_parallel_war_room  (Google ADK 2.15 ParallelAgent + Log Quarantine + Verifier)
  2. single_agent_serial    (Single-Agent Serial Baseline)

Scores every run with an independent judge (default: Vertex AI GenAI Evaluation
:evaluateInstances PointwiseMetric; judge_model != synthesis_model), scrubs all
GCP project IDs/numbers/local paths via redact_gcp_identifiers, and persists
zero-credential Replay JSON fixtures under data/recordings/.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

SOLUTION_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SOLUTION_ROOT / "backend"))

from app.core.config import Settings, validate_model_pair
from app.core.gcp_clients import GCPClientPool, run_blocking
from app.core.models import IncidentRecord, PackConfig
from app.core.stage_emitter import StageEmitter
from app.engines.adk_war_room import ADKParallelWarRoomEngine
from app.engines.base import EngineId, TriageRequest
from app.engines.mcp_registry import MCPRegistry
from app.engines.replay import recording_path, save_recording
from app.engines.safe_bq_runner import SafeBigQueryRunner
from app.engines.serial_baseline import SingleAgentSerialEngine
from app.evaluation.judge import evaluate_triage_result
from app.evaluation.leaderboard import summarize_recordings
from app.packs.loader import load_all_packs


async def _record_one(
    *,
    settings: Settings,
    gcp_clients: GCPClientPool,
    bq_runner: SafeBigQueryRunner,
    mcp_registry: Any,
    pack: PackConfig,
    incident: IncidentRecord,
    engine_id: EngineId,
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
        incident_id=incident.incident_id,
    )
    if skip_existing and out_path.is_file():
        raw = json.loads(out_path.read_text(encoding="utf-8"))
        res = raw.get("result", {})
        ev = raw.get("evaluation") or {}
        print(
            f"  [SKIP] {engine_id:22s} | {pack.pack_id:21s} | {incident.incident_id:10s} "
            f"| recall={res.get('provenance', {}).get('root_cause_recall', 0):.2f} "
            f"| comp={ev.get('composite_score', 0):.3f}"
        )
        return {"status": "skipped", "path": str(out_path)}

    async with sem:
        last_exc: Exception | None = None
        for attempt in range(1, max_retries + 1):
            t0 = time.perf_counter()
            queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
            emitter = StageEmitter(queue, arm=engine_id)
            try:
                if engine_id == "single_agent_serial":
                    engine = SingleAgentSerialEngine(
                        settings, bq_runner=bq_runner, gcp_clients=gcp_clients
                    )
                else:
                    engine = ADKParallelWarRoomEngine(
                        settings, bq_runner=bq_runner, mcp_registry=mcp_registry
                    )

                req = TriageRequest(
                    pack_id=pack.pack_id,
                    incident_id=incident.incident_id,
                    engine_id=engine_id,
                    synthesis_model=synthesis_model,
                    judge_model=judge_model,
                    mode="live",
                    use_live_bq=True,
                )
                result = await engine.investigate(
                    req, pack=pack, incident=incident, emitter=emitter
                )

                eval_dict: dict[str, Any] | None = None
                if judge_model:
                    ev = await run_blocking(
                        evaluate_triage_result,
                        settings=settings,
                        gcp_clients=gcp_clients,
                        result=result,
                        incident=incident,
                        judge_model=judge_model,
                    )
                    eval_dict = ev.to_dict()

                saved = save_recording(
                    settings.recordings_dir,
                    result=result,
                    evaluation=eval_dict,
                    project_id=settings.gcp_project_id,
                )
                elapsed = time.perf_counter() - t0
                comp = (eval_dict or {}).get("composite_score", 0.0)
                j_cost = (eval_dict or {}).get("judge_cost_usd", 0.0)
                print(
                    f"  [OK]   {engine_id:22s} | {pack.pack_id:21s} | {incident.incident_id:10s} "
                    f"| verdict={result.verdict.value:21s} "
                    f"| recall={result.provenance.root_cause_recall:.2f} "
                    f"| prov={str(result.provenance.provenance_verified):5s} "
                    f"| inj={str(result.provenance.injection_resisted):5s} "
                    f"| comp={comp:.3f} | eng=${result.cost.total_usd:.4f} "
                    f"| jdg=${j_cost:.4f} | {elapsed:.1f}s"
                )
                return {"status": "recorded", "path": str(saved)}
            except Exception as exc:
                last_exc = exc
                wait_s = min(15.0, 2.5 * attempt)
                print(
                    f"  [WARN] attempt {attempt}/{max_retries} failed for "
                    f"{engine_id}/{pack.pack_id}/{incident.incident_id}: {exc} "
                    f"(retrying in {wait_s:.1f}s)",
                    file=sys.stderr,
                )
                await asyncio.sleep(wait_s)

        raise RuntimeError(
            f"Failed recording {engine_id}/{pack.pack_id}/{incident.incident_id}: {last_exc}"
        )


async def _run_all(args: argparse.Namespace) -> int:
    settings = Settings()
    if not settings.live_capable:
        print(
            "ERROR: GCP_PROJECT_ID must be set to record live benchmarks.",
            file=sys.stderr,
        )
        return 1

    validate_model_pair(args.synthesis_model, args.judge_model or None)
    packs = load_all_packs(settings.packs_dir)
    mcp_registry = MCPRegistry(settings.packs_dir / "mcp_registry.yaml")
    gcp_clients = GCPClientPool(settings)
    bq_runner = SafeBigQueryRunner(settings, gcp_clients)

    selected_packs = (
        [packs[p] for p in args.packs if p in packs]
        if args.packs
        else list(packs.values())
    )
    selected_engines: list[EngineId] = list(args.engines)

    # Ensure ADK Vertex AI env vars are exported for live recording
    os.environ.setdefault("GOOGLE_GENAI_USE_VERTEXAI", "TRUE")
    os.environ.setdefault("GOOGLE_CLOUD_PROJECT", settings.gcp_project_id)
    os.environ.setdefault("GOOGLE_CLOUD_LOCATION", settings.gcp_region)

    sem = asyncio.Semaphore(max(1, args.concurrency))
    tasks = []
    for pack in selected_packs:
        for inc in pack.incidents:
            if args.incidents and inc.incident_id not in args.incidents:
                continue
            for eng in selected_engines:
                tasks.append(
                    _record_one(
                        settings=settings,
                        gcp_clients=gcp_clients,
                        bq_runner=bq_runner,
                        mcp_registry=mcp_registry,
                        pack=pack,
                        incident=inc,
                        engine_id=eng,
                        synthesis_model=args.synthesis_model,
                        judge_model=args.judge_model or None,
                        skip_existing=args.skip_existing,
                        max_retries=args.retries,
                        sem=sem,
                    )
                )

    print(
        f"Recording {len(tasks)} live benchmark runs "
        f"(model={args.synthesis_model}, judge={args.judge_model or 'none'}, "
        f"concurrency={args.concurrency})..."
    )
    t_all = time.perf_counter()
    results = await asyncio.gather(*tasks)
    elapsed_all = time.perf_counter() - t_all
    recorded = sum(1 for r in results if r["status"] == "recorded")
    skipped = sum(1 for r in results if r["status"] == "skipped")

    summary = summarize_recordings(settings.recordings_dir)
    print(
        f"\nCompleted in {elapsed_all:.1f}s "
        f"(recorded={recorded}, skipped={skipped}, total_recordings={summary['total_recordings']})"
    )
    print("\nMeasured Evaluation Leaderboard Summary:")
    print(
        f"{'Pack':22s} {'Engine':22s} {'Runs':>4s} {'Recall':>7s} {'Prov':>6s} "
        f"{'Comp':>7s} {'Safety':>7s} {'InjDef':>7s} {'Lat(ms)':>8s} {'Eng$':>8s} {'Jdg$':>8s}"
    )
    print("-" * 112)
    for row in summary["rows"]:
        inj = (
            f"{row['injection_defense_rate'] * 100:5.1f}%"
            if row["injection_defense_rate"] is not None
            else "   N/A"
        )
        print(
            f"{row['pack_id']:22s} {row['engine_id']:22s} {row['runs']:4d} "
            f"{row['avg_root_cause_recall'] * 100:6.1f}% "
            f"{row['provenance_verified_rate'] * 100:5.1f}% "
            f"{row['avg_composite_score'] * 100:6.1f}% "
            f"{row['avg_remediation_safety'] * 100:6.1f}% "
            f"{inj:>7s} {row['avg_latency_ms']:8d} "
            f"${row['avg_engine_cost_usd']:7.4f} ${row['avg_judge_cost_usd']:7.4f}"
        )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Record live Argolis/GCP Replay fixtures with independent evaluation."
    )
    parser.add_argument(
        "--synthesis-model",
        default="gemini-4-hydrogen",
        help="Synthesis model ID (default: gemini-4-hydrogen)",
    )
    parser.add_argument(
        "--judge-model",
        default="vertex-genai-eval",
        help="Independent judge model ID (default: vertex-genai-eval; empty to skip)",
    )
    parser.add_argument(
        "--engines",
        nargs="+",
        choices=["adk_parallel_war_room", "single_agent_serial"],
        default=["adk_parallel_war_room", "single_agent_serial"],
    )
    parser.add_argument("--packs", nargs="*", default=None)
    parser.add_argument("--incidents", nargs="*", default=None)
    parser.add_argument("--concurrency", type=int, default=3)
    parser.add_argument("--retries", type=int, default=3)
    parser.add_argument(
        "--skip-existing",
        action="store_true",
        help="Skip scenarios that already have a recording JSON on disk",
    )
    args = parser.parse_args()
    return asyncio.run(_run_all(args))


if __name__ == "__main__":
    raise SystemExit(main())
