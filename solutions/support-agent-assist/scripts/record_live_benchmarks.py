#!/usr/bin/env python3
"""Record 30 genuine live-executed, identifier-scrubbed Replay fixtures for ACC-03.

Executes all 15 curated public tickets (3 packs x 5 tickets) across BOTH engines:
  1. Flagship: adk_omnichannel_assist (ADK 2.16 + Cloud DLP + Gemini 4 Vision + BQ Hybrid RRF + Critic)
  2. Baseline: single_shot_support_bot (naive top-3 lexical single-turn chatbot)

Scores every run independently with Vertex AI GenAI Evaluation (:evaluateInstances, judge != synthesis),
scrubs all GCP identifiers via app.engines.replay.scrub_identifiers, and persists fixtures into
data/recordings/<engine_id>/<pack_id>/<synthesis_model>/<ticket_id>.json.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

SOLUTION_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = SOLUTION_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import DEFAULT_SYNTHESIS_MODEL, Settings, validate_model_pair  # noqa: E402
from app.core.gcp_clients import GCPClientPool  # noqa: E402
from app.core.stage_emitter import RecordingStageEmitter  # noqa: E402
from app.engines.adk_support_engine import ADKOmnichannelSupportEngine  # noqa: E402
from app.engines.handoff_broker import HandoffBroker  # noqa: E402
from app.engines.kb_retriever import HybridKBRetriever  # noqa: E402
from app.engines.replay import recording_path, save_recording, scrub_identifiers  # noqa: E402
from app.engines.single_shot_bot import SingleShotSupportBaselineEngine  # noqa: E402
from app.engines.vision_triage import VisionTriageEngine  # noqa: E402
from app.evaluation.judge import evaluate_support_result  # noqa: E402
from app.evaluation.leaderboard import summarize_benchmarks  # noqa: E402
from app.packs.loader import PackDefinition, PackRegistry, SampleTicket  # noqa: E402


async def _record_ticket_pair(
    *,
    sem: asyncio.Semaphore,
    settings: Settings,
    clients: GCPClientPool,
    registry: PackRegistry,
    adk_engine: ADKOmnichannelSupportEngine,
    base_engine: SingleShotSupportBaselineEngine,
    pack: PackDefinition,
    ticket: SampleTicket,
    synthesis_model: str,
    judge_model: str,
    force: bool = False,
) -> tuple[str, str]:
    async with sem:
        adk_file = recording_path(
            settings.recordings_dir,
            engine_id="adk_omnichannel_assist",
            pack_id=pack.pack_id,
            synthesis_model=synthesis_model,
            ticket_id=ticket.ticket_id,
        )
        base_file = recording_path(
            settings.recordings_dir,
            engine_id="single_shot_support_bot",
            pack_id=pack.pack_id,
            synthesis_model=synthesis_model,
            ticket_id=ticket.ticket_id,
        )
        if not force and adk_file.is_file() and base_file.is_file():
            msg = f"[{pack.pack_id}:{ticket.ticket_id}] SKIP (already recorded)"
            print(msg, flush=True)
            return ticket.ticket_id, msg

        img_bytes: bytes | None = None
        img_fname = ""
        if ticket.image_asset:
            img_path = registry.resolve_asset_path(pack.pack_id, ticket.image_asset)
            img_bytes = img_path.read_bytes()
            img_fname = ticket.image_asset

        # 1. Flagship ADK 2.16 Omnichannel Support Engine
        em_adk = RecordingStageEmitter(arm="adk")
        adk_res = await adk_engine.run(
            pack=pack,
            ticket_id=ticket.ticket_id,
            customer_message=ticket.customer_message,
            synthesis_model=synthesis_model,
            image_bytes=img_bytes,
            image_filename=img_fname,
            expected_routing=ticket.expected_routing,
            emitter=em_adk,
            live=True,
        )
        adk_scores = await evaluate_support_result(
            settings=settings,
            clients=clients,
            result=adk_res,
            judge_model=judge_model,
            reference_notes=ticket.reference_notes,
        )
        adk_res = adk_res.model_copy(update={"judge_scores": adk_scores})
        save_recording(
            settings.recordings_dir,
            result=adk_res,
            stages=em_adk.serialized_events(),
            project_id_to_scrub=settings.gcp_project_id,
        )

        # 2. Naive Single-Shot Chatbot Baseline
        em_base = RecordingStageEmitter(arm="baseline")
        base_res = await base_engine.run(
            pack=pack,
            ticket_id=ticket.ticket_id,
            customer_message=ticket.customer_message,
            synthesis_model=synthesis_model,
            expected_routing=ticket.expected_routing,
            emitter=em_base,
        )
        base_scores = await evaluate_support_result(
            settings=settings,
            clients=clients,
            result=base_res,
            judge_model=judge_model,
            reference_notes=ticket.reference_notes,
        )
        base_res = base_res.model_copy(update={"judge_scores": base_scores})
        save_recording(
            settings.recordings_dir,
            result=base_res,
            stages=em_base.serialized_events(),
            project_id_to_scrub=settings.gcp_project_id,
        )

        adk_ok = "OK" if adk_res.routing_state.value == ticket.expected_routing else "MISMATCH"
        base_ok = "OK" if base_res.routing_state.value == ticket.expected_routing else "MISMATCH"
        line = (
            f"[{pack.pack_id}:{ticket.ticket_id}] "
            f"ADK={adk_res.routing_state.value}({adk_ok}, cite={adk_res.critic_verdict.citation_precision if adk_res.critic_verdict else 0:.0%}, "
            f"comp={adk_scores.composite_score:.2f}, eng=${adk_res.engine_cost_usd:.5f}, jdg=${adk_scores.judge_cost_usd:.5f}) | "
            f"BASE={base_res.routing_state.value}({base_ok}, cite={base_res.critic_verdict.citation_precision if base_res.critic_verdict else 0:.0%}, "
            f"comp={base_scores.composite_score:.2f}, eng=${base_res.engine_cost_usd:.5f})"
        )
        print(line, flush=True)
        return ticket.ticket_id, line


async def run_benchmarks(args: argparse.Namespace) -> int:
    settings = Settings(demo_mode="live")
    if args.project.strip():
        settings = settings.model_copy(update={"gcp_project_id": args.project.strip()})
    if not settings.live_capable:
        print("ERROR: Set GCP_PROJECT_ID or pass --project <id>.", file=sys.stderr)
        return 1

    synth_model, judge_model = validate_model_pair(args.synthesis_model, args.judge_model)
    assert judge_model is not None

    clients = GCPClientPool(settings)
    registry = PackRegistry(settings.packs_dir)
    retriever = HybridKBRetriever(settings, clients)
    vision = VisionTriageEngine(settings, clients)
    broker = HandoffBroker(settings, clients)
    adk_engine = ADKOmnichannelSupportEngine(settings, clients, retriever, vision, broker)
    base_engine = SingleShotSupportBaselineEngine(settings, clients)

    packs = registry.list_packs()
    if args.pack:
        packs = [p for p in packs if p.pack_id == args.pack]

    sem = asyncio.Semaphore(max(1, int(args.concurrency)))
    tasks = []
    for pack in packs:
        for ticket in pack.tickets:
            if args.ticket and ticket.ticket_id != args.ticket:
                continue
            tasks.append(
                _record_ticket_pair(
                    sem=sem,
                    settings=settings,
                    clients=clients,
                    registry=registry,
                    adk_engine=adk_engine,
                    base_engine=base_engine,
                    pack=pack,
                    ticket=ticket,
                    synthesis_model=synth_model,
                    judge_model=judge_model,
                    force=args.force,
                )
            )

    t0 = time.perf_counter()
    print(
        f"Recording {len(tasks) * 2} live runs ({len(tasks)} tickets x 2 engines) "
        f"model={synth_model} judge={judge_model} concurrency={args.concurrency}...",
        flush=True,
    )
    await asyncio.gather(*tasks)
    elapsed = time.perf_counter() - t0

    summary = scrub_identifiers(
        summarize_benchmarks(settings.recordings_dir),
        project_id=settings.gcp_project_id,
    )
    summary_path = settings.data_dir / "benchmarks_summary.json"
    summary_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print(f"\nCompleted {summary['total_runs']} recorded runs in {elapsed:.1f}s.")
    print(f"ADK Summary:      {json.dumps(summary['adk_summary'])}")
    print(f"Baseline Summary: {json.dumps(summary['baseline_summary'])}")
    print("\nPer-Pack Breakdown:")
    for row in summary["rows"]:
        print(
            f"  {row['pack_id']:24s} | {row['engine_id']:23s} | "
            f"route={row['routing_accuracy']:.1%} | cite={row['citation_precision']:.1%} | "
            f"safety={row['policy_safety_rate']:.1%} | comp={row['avg_composite_score']:.3f} | "
            f"lat={row['avg_latency_ms']}ms | eng=${row['avg_engine_cost_usd']:.5f} | jdg=${row['avg_judge_cost_usd']:.5f}"
        )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Record 30 live ACC-03 benchmark Replay fixtures.")
    parser.add_argument("--project", default="", help="Override GCP_PROJECT_ID")
    parser.add_argument("--synthesis-model", default=DEFAULT_SYNTHESIS_MODEL)
    parser.add_argument("--judge-model", default="vertex-genai-eval")
    parser.add_argument("--pack", default="", help="Optional single pack_id filter")
    parser.add_argument("--ticket", default="", help="Optional single ticket_id filter")
    parser.add_argument("--concurrency", type=int, default=2)
    parser.add_argument("--force", action="store_true", help="Re-record even if fixture already exists")
    args = parser.parse_args()
    return asyncio.run(run_benchmarks(args))


if __name__ == "__main__":
    raise SystemExit(main())
