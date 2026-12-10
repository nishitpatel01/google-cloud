"""FastAPI HTTP & SSE Runtime for ACC-01 Multimodal Packet Adjudicator & Active-Learning SFT Factory."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, AsyncGenerator, Literal

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.core.config import (
    DEFAULT_SFT_BASE_MODEL,
    DEFAULT_SYNTHESIS_MODEL,
    MODEL_CATALOG,
    TCO_MODEL_IDS,
    Settings,
    validate_model_pair,
)
from app.core.gcp_clients import GCPClientPool, run_blocking
from app.core.models import (
    AdjudicationRunResult,
    IllegalStateTransitionError,
    PacketAdjudicationState,
)
from app.core.pricing import build_sft_pareto_curve, estimate_monthly_tco
from app.core.security import PromptBlockedError, screen_with_model_armor
from app.core.ssrf_guard import SSRFViolationError
from app.core.stage_emitter import StageEmitter
from app.engines.adk_adjudicator import ADKMultimodalAdjudicator
from app.engines.hitl_broker import HITLDecisionBroker
from app.engines.replay import ReplayStore
from app.engines.sft_exporter import ActiveLearningSFTExporter
from app.engines.single_shot_reviewer import SingleShotPacketReviewer
from app.evaluation.judge import evaluate_adjudication_result
from app.evaluation.leaderboard import summarize_benchmarks
from app.ingestion.packet_ingestor import (
    BYOPacketAndPolicyIngestor,
    UploadTooLargeError,
    UploadValidationError,
)
from app.packs.loader import PackDefinition, PackRegistry


@dataclass
class AppServices:
    settings: Settings
    registry: PackRegistry
    clients: GCPClientPool
    adk_engine: ADKMultimodalAdjudicator
    baseline_engine: SingleShotPacketReviewer
    hitl_broker: HITLDecisionBroker
    sft_exporter: ActiveLearningSFTExporter
    replay_store: ReplayStore
    ingestor: BYOPacketAndPolicyIngestor
    live_results: list[AdjudicationRunResult] = field(default_factory=list)


# ── Request Models ────────────────────────────────────────────────────────────


class AdjudicateRequest(BaseModel):
    pack_id: str
    case_id: str
    synthesis_model: str = DEFAULT_SYNTHESIS_MODEL
    mode: Literal["replay", "live"] | None = None
    override_text: str = Field(default="", max_length=12000)
    upload_id: str = ""


class CompareRequest(BaseModel):
    pack_id: str
    case_id: str
    synthesis_model: str = DEFAULT_SYNTHESIS_MODEL
    judge_model: str = "vertex-genai-eval"
    mode: Literal["replay", "live"] | None = None


class OpenHITLRequest(BaseModel):
    pack_id: str
    case_id: str
    original_state: PacketAdjudicationState = PacketAdjudicationState.HITL_REVIEW_REQUIRED
    run_id: str = ""
    letter_draft: str = ""


class EditHITLRequest(BaseModel):
    reviewer_disposition: Literal[
        "APPROVE_DRAFT",
        "ESCALATE_MEDICAL_DIRECTOR",
        "ESCALATE_SIU_FRAUD",
        "REQUEST_MISSING_INFO",
        "CONFIRM_INJECTION_BLOCK",
        "CORRECT_AND_APPROVE",
    ]
    corrected_fields: dict[str, Any] = Field(default_factory=dict)
    reviewer_notes: str = Field(default="", max_length=4000)
    add_to_sft_golden: bool = True


class ApproveHITLRequest(BaseModel):
    approved_by: str = Field(min_length=2, max_length=120)
    payload_sha256: str = Field(min_length=16, max_length=128)


class FinalizeHITLRequest(BaseModel):
    payload_sha256: str = Field(min_length=16, max_length=128)
    approval_token: str = Field(min_length=8, max_length=128)
    webhook_url: str = ""


class SFTExportRequest(BaseModel):
    pack_id: str = "customs_sft_factory"


class SFTLaunchRequest(BaseModel):
    job_id: str
    base_model: str = DEFAULT_SFT_BASE_MODEL
    execute_live_tuning: bool = False


class TCOEstimateRequest(BaseModel):
    monthly_packets: int = Field(default=5_000, ge=100, le=500_000)
    synthesis_model: str = DEFAULT_SYNTHESIS_MODEL
    manual_case_cost_usd: float = Field(default=28.0, ge=2.0, le=500.0)
    avg_pages_per_packet: int = Field(default=6, ge=1, le=50)
    straight_through_rate: float = Field(default=0.58, ge=0.10, le=0.85)
    exception_time_savings_rate: float = Field(default=0.65, ge=0.15, le=0.85)
    use_docai_layout: bool = True
    enable_tier2_fhir_iap: bool = True


def _serialize_pack(pack: PackDefinition, byo_policies: list[Any], byo_packets: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "pack_id": pack.pack_id,
        "title": pack.title,
        "industry": pack.industry,
        "persona": pack.persona,
        "tagline": pack.tagline,
        "manual_case_cost_usd": pack.manual_case_cost_usd,
        "target_stp_rate": pack.target_stp_rate,
        "hitl_dollar_threshold": pack.hitl_dollar_threshold,
        "hitl_confidence_threshold": pack.hitl_confidence_threshold,
        "allow_auto_denial": pack.allow_auto_denial,
        "public_data_badge": pack.public_data_badge,
        "real_public_share_pct": pack.real_public_share_pct,
        "supports_vision": pack.supports_vision,
        "supports_sft_flywheel": pack.supports_sft_flywheel,
        "criteria_rubric": [
            {
                "criterion_id": c.criterion_id,
                "label": c.label,
                "description": c.description,
                "required_policy_ids": c.required_policy_ids,
            }
            for c in pack.criteria_rubric
        ],
        "policy_count": len(pack.policy_chunks) + len(byo_policies),
        "cases": [
            {
                "case_id": c.case_id,
                "title": c.title,
                "sla_priority": c.sla_priority,
                "claimant_or_entity": c.claimant_or_entity,
                "reference_number": c.reference_number,
                "amount_usd": c.amount_usd,
                "packet_summary": c.packet_summary,
                "pdf_asset": c.pdf_asset,
                "page_png_assets": c.page_png_assets,
                "photo_asset": c.photo_asset,
                "audio_transcript": c.audio_transcript,
                "expected_state": c.expected_state,
                "expected_contradiction": c.expected_contradiction,
                "is_adversarial_injection": c.is_adversarial_injection,
                "is_low_confidence_sft_candidate": c.is_low_confidence_sft_candidate,
                "manual_review_cost_usd": c.manual_review_cost_usd,
            }
            for c in pack.cases
        ],
        "byo_packets": byo_packets,
    }


def _sse_line(event_name: str, payload: dict[str, Any]) -> str:
    return f"event: {event_name}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


def build_api_router(services: AppServices) -> APIRouter:
    router = APIRouter(prefix="/api/v1")

    @router.get("/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "solution_id": "acc01",
            "version": services.settings.app_version,
            "mode": services.settings.demo_mode,
            "live_capable": services.settings.live_capable,
            "docai_configured": services.settings.docai_configured,
            "model_armor_configured": services.settings.model_armor_configured,
            "packs_loaded": len(services.registry.list_packs()),
        }

    @router.get("/config")
    async def get_config() -> dict[str, Any]:
        return {
            "solution_id": "acc01",
            "version": services.settings.app_version,
            "default_mode": services.settings.demo_mode,
            "live_capable": services.settings.live_capable,
            "docai_configured": services.settings.docai_configured,
            "model_armor_configured": services.settings.model_armor_configured,
            "default_synthesis_model": DEFAULT_SYNTHESIS_MODEL,
            "default_judge_model": "vertex-genai-eval",
            "default_sft_base_model": DEFAULT_SFT_BASE_MODEL,
            "enforce_zero_auto_denial": services.settings.enforce_zero_auto_denial,
            "models": [
                {
                    "model_id": s.model_id,
                    "display_name": s.display_name,
                    "provider": s.provider,
                    "location": s.location,
                    "input_cost_per_1m_usd": s.input_cost_per_1m_usd,
                    "output_cost_per_1m_usd": s.output_cost_per_1m_usd,
                    "supports_synthesis": s.supports_synthesis,
                    "supports_judge": s.supports_judge,
                    "supports_vision": s.supports_vision,
                    "supports_sft": s.supports_sft,
                    "notes": s.notes,
                }
                for s in MODEL_CATALOG.values()
            ],
            "tco_model_ids": list(TCO_MODEL_IDS),
        }

    @router.get("/releases")
    async def get_releases() -> dict[str, Any]:
        rel_path = services.settings.data_dir / "releases.json"
        if not rel_path.is_file():
            return {"solution_id": "acc01", "releases": []}
        return json.loads(rel_path.read_text(encoding="utf-8"))

    @router.get("/packs")
    async def list_packs() -> dict[str, Any]:
        packs = [
            _serialize_pack(
                p,
                services.ingestor.list_policies(pack_id=p.pack_id),
                services.ingestor.list_packets(pack_id=p.pack_id),
            )
            for p in services.registry.list_packs()
        ]
        return {"packs": packs}

    @router.get("/packs/{pack_id}")
    async def get_pack(pack_id: str) -> dict[str, Any]:
        try:
            pack = services.registry.get_pack(pack_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        data = _serialize_pack(
            pack,
            services.ingestor.list_policies(pack_id=pack.pack_id),
            services.ingestor.list_packets(pack_id=pack.pack_id),
        )
        data["policy_chunks"] = [
            c.model_dump() for c in pack.policy_chunks + services.ingestor.list_policies(pack_id=pack.pack_id)
        ]
        data["ledger_entries"] = [
            {
                "record_id": e.record_id,
                "case_id": e.case_id,
                "entity_name": e.entity_name,
                "reference_code": e.reference_code,
                "amount_usd": e.amount_usd,
                "status": e.status,
                "event_date": e.event_date,
                "metadata": e.metadata,
            }
            for e in pack.ledger_entries
        ]
        return data

    @router.get("/packs/{pack_id}/assets/{filename}")
    async def get_pack_asset(pack_id: str, filename: str) -> FileResponse:
        try:
            asset_path = services.registry.resolve_asset_path(pack_id, filename)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        media_type = "application/pdf" if asset_path.suffix.lower() == ".pdf" else "image/png"
        return FileResponse(asset_path, media_type=media_type)

    # ── Adjudication SSE Stream ───────────────────────────────────────────────

    @router.post("/adjudicate/stream")
    async def adjudicate_stream(req: AdjudicateRequest) -> StreamingResponse:
        try:
            validate_model_pair(req.synthesis_model, None)
            pack = services.registry.get_pack(req.pack_id)
        except (KeyError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        byo_rec = None
        if req.upload_id:
            try:
                byo_rec = services.ingestor.get_packet(req.upload_id)
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
        else:
            try:
                services.registry.get_case(req.pack_id, req.case_id)
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc

        eff_mode = req.mode or services.settings.demo_mode
        if eff_mode == "live" and not services.settings.live_capable:
            eff_mode = "replay"

        # Screen custom override text with Model Armor REST v1 when live + configured
        if eff_mode == "live" and req.override_text.strip() and services.settings.model_armor_configured:
            try:
                await run_blocking(
                    screen_with_model_armor,
                    settings=services.settings,
                    text=req.override_text,
                    mode="user_prompt",
                    raise_on_block=True,
                )
            except PromptBlockedError as exc:
                raise HTTPException(status_code=403, detail=str(exc)) from exc

        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        emitter = StageEmitter(queue=queue)

        async def _producer() -> None:
            try:
                if eff_mode == "live":
                    res = await services.adk_engine.adjudicate(
                        pack_id=req.pack_id,
                        case_id=req.case_id,
                        synthesis_model=req.synthesis_model,
                        emitter=emitter,
                        override_text=req.override_text,
                        custom_case=byo_rec.case if byo_rec else None,
                        custom_pdf_path=byo_rec.pdf_path if byo_rec else None,
                    )
                    services.live_results.append(res)
                else:
                    if byo_rec is not None:
                        res = await services.adk_engine.adjudicate(
                            pack_id=req.pack_id,
                            case_id=byo_rec.case.case_id,
                            synthesis_model=req.synthesis_model,
                            emitter=emitter,
                            custom_case=byo_rec.case,
                            custom_pdf_path=byo_rec.pdf_path,
                            record_telemetry=False,
                        )
                    else:
                        res, _ = await services.replay_store.replay_or_fallback(
                            pack_id=req.pack_id,
                            case_id=req.case_id,
                            engine_id="adk_multimodal_adjudicator",
                            synthesis_model=req.synthesis_model,
                            emitter=emitter,
                        )

                # Auto-open an editable HITL review session synced to this adjudication run
                hitl_rec = services.hitl_broker.open_review(
                    pack_id=res.pack_id,
                    case_id=res.case_id,
                    original_state=res.decision_state,
                    run_id=res.run_id,
                    letter_draft=res.draft_letter,
                )
                await queue.put(
                    {
                        "type": "complete",
                        "data": {
                            "result": res.model_dump(),
                            "hitl_decision": hitl_rec.model_dump(),
                            "pack_allow_auto_denial": pack.allow_auto_denial,
                        },
                    }
                )
            except Exception as exc:
                await queue.put({"type": "error", "data": {"detail": str(exc)}})
            finally:
                await queue.put({"type": "_eof", "data": {}})

        async def _event_stream() -> AsyncGenerator[str, None]:
            task = asyncio.create_task(_producer())
            try:
                while True:
                    msg = await queue.get()
                    if msg["type"] == "_eof":
                        break
                    yield _sse_line(msg["type"], msg["data"])
            finally:
                if not task.done():
                    task.cancel()

        return StreamingResponse(
            _event_stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    # ── Head-to-Head Comparison SSE Stream (/compare/stream) ──────────────────

    @router.post("/compare/stream")
    async def compare_stream(req: CompareRequest) -> StreamingResponse:
        try:
            validate_model_pair(req.synthesis_model, req.judge_model)
            case = services.registry.get_case(req.pack_id, req.case_id)
        except (KeyError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        eff_mode = req.mode or services.settings.demo_mode
        if eff_mode == "live" and not services.settings.live_capable:
            eff_mode = "replay"

        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        adk_emitter = StageEmitter(queue=queue, arm="adk")
        base_emitter = StageEmitter(queue=queue, arm="baseline")

        async def _producer() -> None:
            try:
                if eff_mode == "live":
                    adk_res, base_res = await asyncio.gather(
                        services.adk_engine.adjudicate(
                            pack_id=req.pack_id,
                            case_id=req.case_id,
                            synthesis_model=req.synthesis_model,
                            emitter=adk_emitter,
                        ),
                        services.baseline_engine.adjudicate(
                            pack_id=req.pack_id,
                            case_id=req.case_id,
                            synthesis_model=req.synthesis_model,
                            emitter=base_emitter,
                        ),
                    )
                    adk_scores, base_scores = await asyncio.gather(
                        evaluate_adjudication_result(
                            settings=services.settings,
                            clients=services.clients,
                            result=adk_res,
                            judge_model=req.judge_model,
                            expected_state=case.expected_state,
                            reference_notes=case.reference_notes,
                        ),
                        evaluate_adjudication_result(
                            settings=services.settings,
                            clients=services.clients,
                            result=base_res,
                            judge_model=req.judge_model,
                            expected_state=case.expected_state,
                            reference_notes=case.reference_notes,
                        ),
                    )
                    adk_res = adk_res.model_copy(
                        update={"expected_state": case.expected_state, "judge_scores": adk_scores}
                    )
                    base_res = base_res.model_copy(
                        update={"expected_state": case.expected_state, "judge_scores": base_scores}
                    )
                    services.live_results.extend([adk_res, base_res])
                else:
                    (adk_res, adk_js), (base_res, base_js) = await asyncio.gather(
                        services.replay_store.replay_or_fallback(
                            pack_id=req.pack_id,
                            case_id=req.case_id,
                            engine_id="adk_multimodal_adjudicator",
                            synthesis_model=req.synthesis_model,
                            emitter=adk_emitter,
                        ),
                        services.replay_store.replay_or_fallback(
                            pack_id=req.pack_id,
                            case_id=req.case_id,
                            engine_id="single_shot_packet_reviewer",
                            synthesis_model=req.synthesis_model,
                            emitter=base_emitter,
                        ),
                    )
                    if not adk_js:
                        adk_s = await evaluate_adjudication_result(
                            settings=services.settings,
                            clients=services.clients,
                            result=adk_res,
                            judge_model=req.judge_model,
                            expected_state=case.expected_state,
                        )
                        adk_res = adk_res.model_copy(update={"judge_scores": adk_s})
                    if not base_js:
                        base_s = await evaluate_adjudication_result(
                            settings=services.settings,
                            clients=services.clients,
                            result=base_res,
                            judge_model=req.judge_model,
                            expected_state=case.expected_state,
                        )
                        base_res = base_res.model_copy(update={"judge_scores": base_s})

                await queue.put(
                    {
                        "type": "complete",
                        "data": {
                            "pack_id": req.pack_id,
                            "case_id": req.case_id,
                            "expected_state": case.expected_state,
                            "adk_result": adk_res.model_dump(),
                            "baseline_result": base_res.model_dump(),
                        },
                    }
                )
            except Exception as exc:
                await queue.put({"type": "error", "data": {"detail": str(exc)}})
            finally:
                await queue.put({"type": "_eof", "data": {}})

        async def _event_stream() -> AsyncGenerator[str, None]:
            task = asyncio.create_task(_producer())
            try:
                while True:
                    msg = await queue.get()
                    if msg["type"] == "_eof":
                        break
                    yield _sse_line(msg["type"], msg["data"])
            finally:
                if not task.done():
                    task.cancel()

        return StreamingResponse(
            _event_stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    # ── Two-Click SHA-256 HITL Reviewer Sign-Off Endpoints ────────────────────

    @router.get("/hitl/decisions")
    async def list_hitl_decisions(pack_id: str | None = Query(default=None)) -> dict[str, Any]:
        return {
            "decisions": [d.model_dump() for d in services.hitl_broker.list_decisions(pack_id=pack_id)]
        }

    @router.post("/hitl/open")
    async def open_hitl_decision(req: OpenHITLRequest) -> dict[str, Any]:
        rec = services.hitl_broker.open_review(
            pack_id=req.pack_id,
            case_id=req.case_id,
            original_state=req.original_state,
            run_id=req.run_id,
            letter_draft=req.letter_draft,
        )
        return {"decision": rec.model_dump()}

    @router.post("/hitl/{decision_id}/edit")
    async def edit_hitl_decision(decision_id: str, req: EditHITLRequest) -> dict[str, Any]:
        try:
            rec = services.hitl_broker.save_analyst_edits(
                decision_id,
                reviewer_disposition=req.reviewer_disposition,
                corrected_fields=req.corrected_fields,
                reviewer_notes=req.reviewer_notes,
                add_to_sft_golden=req.add_to_sft_golden,
            )
            return {"decision": rec.model_dump()}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except IllegalStateTransitionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @router.post("/hitl/{decision_id}/approve")
    async def approve_hitl_decision(decision_id: str, req: ApproveHITLRequest) -> dict[str, Any]:
        try:
            rec = services.hitl_broker.approve_decision(
                decision_id,
                approved_by=req.approved_by,
                payload_sha256=req.payload_sha256,
            )
            return {"decision": rec.model_dump()}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except IllegalStateTransitionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @router.post("/hitl/{decision_id}/finalize")
    async def finalize_hitl_decision(decision_id: str, req: FinalizeHITLRequest) -> dict[str, Any]:
        try:
            rec, golden = services.hitl_broker.finalize_decision(
                decision_id,
                payload_sha256=req.payload_sha256,
                approval_token=req.approval_token,
                webhook_url=req.webhook_url,
            )
            return {
                "decision": rec.model_dump(),
                "golden_correction": golden.model_dump() if golden else None,
            }
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except SSRFViolationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except IllegalStateTransitionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    # ── Active-Learning SFT Flywheel Endpoints ────────────────────────────────

    @router.get("/sft/status")
    async def get_sft_status(pack_id: str | None = Query(default=None)) -> dict[str, Any]:
        corrections = services.sft_exporter.list_corrections(pack_id=pack_id)
        jobs = services.sft_exporter.list_jobs(pack_id=pack_id)
        return {
            "corrections": [c.model_dump() for c in corrections],
            "jobs": [j.model_dump() for j in jobs],
            "pareto_curve": build_sft_pareto_curve(golden_examples_count=max(40, len(corrections) * 20)),
        }

    @router.post("/sft/export")
    async def export_sft_jsonl(req: SFTExportRequest) -> dict[str, Any]:
        return services.sft_exporter.export_golden_jsonl(pack_id=req.pack_id)

    @router.post("/sft/launch")
    async def launch_sft_job(req: SFTLaunchRequest) -> dict[str, Any]:
        try:
            return services.sft_exporter.launch_sft_tuning(
                job_id=req.job_id,
                base_model=req.base_model,
                execute_live_tuning=req.execute_live_tuning,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except IllegalStateTransitionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    # ── BYO Policy & Multimodal Packet Upload Endpoints ───────────────────────

    @router.get("/ingest/items")
    async def list_ingested_items(pack_id: str | None = Query(default=None)) -> dict[str, Any]:
        return {
            "policies": [c.model_dump() for c in services.ingestor.list_policies(pack_id=pack_id)],
            "packets": services.ingestor.list_packets(pack_id=pack_id),
        }

    @router.post("/ingest/policy")
    async def upload_byo_policy(
        pack_id: str = Form(...),
        topic: str = Form("custom_policy"),
        file: UploadFile = File(...),
    ) -> dict[str, Any]:
        try:
            services.registry.get_pack(pack_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        raw = await file.read()
        try:
            return await services.ingestor.ingest_policy_document(
                pack_id=pack_id,
                filename=file.filename or "",
                raw_bytes=raw,
                topic=topic,
            )
        except UploadTooLargeError as exc:
            raise HTTPException(status_code=413, detail=str(exc)) from exc
        except UploadValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/ingest/packet")
    async def upload_byo_packet(
        pack_id: str = Form(...),
        amount_usd: float = Form(0.0),
        claimant_or_entity: str = Form("Customer Uploaded Packet"),
        file: UploadFile = File(...),
    ) -> dict[str, Any]:
        try:
            services.registry.get_pack(pack_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        raw = await file.read()
        try:
            return await services.ingestor.ingest_packet_pdf(
                pack_id=pack_id,
                filename=file.filename or "",
                raw_bytes=raw,
                amount_usd=amount_usd,
                claimant_or_entity=claimant_or_entity,
            )
        except UploadTooLargeError as exc:
            raise HTTPException(status_code=413, detail=str(exc)) from exc
        except UploadValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/ingest/packets/{upload_id}/page/{page_num}")
    async def get_byo_packet_page(upload_id: str, page_num: int) -> FileResponse:
        try:
            png_path = services.ingestor.get_packet_page_png(upload_id, page_num)
        except (KeyError, FileNotFoundError) as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return FileResponse(png_path, media_type="image/png")

    @router.delete("/ingest/{item_id}")
    async def delete_ingested_item(item_id: str) -> dict[str, Any]:
        if not services.ingestor.delete_item(item_id):
            raise HTTPException(status_code=404, detail=f"Ingested item {item_id!r} not found")
        return {"deleted": item_id}

    # ── Benchmarks & TCO / ROI Endpoints ──────────────────────────────────────

    @router.get("/benchmarks/summary")
    async def get_benchmarks_summary() -> dict[str, Any]:
        return summarize_benchmarks(
            replay_store=services.replay_store,
            registry=services.registry,
            extra_results=services.live_results,
        )

    @router.post("/tco/estimate")
    async def post_tco_estimate(req: TCOEstimateRequest) -> dict[str, Any]:
        try:
            return estimate_monthly_tco(
                monthly_packets=req.monthly_packets,
                synthesis_model=req.synthesis_model,
                manual_case_cost_usd=req.manual_case_cost_usd,
                avg_pages_per_packet=req.avg_pages_per_packet,
                straight_through_rate=req.straight_through_rate,
                exception_time_savings_rate=req.exception_time_savings_rate,
                use_docai_layout=req.use_docai_layout,
                enable_tier2_fhir_iap=req.enable_tier2_fhir_iap,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    return router
