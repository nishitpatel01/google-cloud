"""FastAPI HTTP & SSE Runtime for STR-06 Live Field-Technician Visual Copilot & Safety Guardian."""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import uuid
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from typing import Any, Literal

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from app.core.config import (
    DEFAULT_LIVE_MODEL,
    DEFAULT_SYNTHESIS_MODEL,
    MODEL_CATALOG,
    TCO_MODEL_IDS,
    Settings,
    validate_model_pair,
)
from app.core.gcp_clients import GCPClientPool
from app.core.models import (
    FieldInspectionResult,
    FieldSafetyState,
    SOPStepResult,
    SOPStepStatus,
    SafetyIncidentRecord,
    SafetyInterlockVerdict,
    StageEvent,
    TCOEstimateRequest,
    StickerInjectionFinding,
)
from app.core.pricing import calculate_monthly_tco_and_roi
from app.core.security import PromptBlockedError, screen_with_model_armor
from app.core.stage_emitter import StageEmitter
from app.engines.adk_safety_copilot import ADKSafetyCopilotEngine
from app.engines.ehs_broker import EHSWorkOrderBroker
from app.engines.live_session_bridge import LiveSessionBridge
from app.engines.manual_retriever import ManualRetriever
from app.engines.replay import ReplayStore
from app.engines.single_shot_assistant import SingleShotFieldAssistant
from app.evaluation.judge import evaluate_inspection_result
from app.evaluation.leaderboard import summarize_benchmarks
from app.ingestion.manual_ingestor import (
    BYOManualIngestor,
    ManualInjectionBlockedError,
    UploadTooLargeError,
    UploadValidationError,
)
from app.packs.loader import PackRegistry


@dataclass
class AppServices:
    settings: Settings
    registry: PackRegistry
    clients: GCPClientPool
    retriever: ManualRetriever
    live_bridge: LiveSessionBridge
    adk_engine: ADKSafetyCopilotEngine
    baseline_engine: SingleShotFieldAssistant
    ehs_broker: EHSWorkOrderBroker
    replay_store: ReplayStore
    ingestor: BYOManualIngestor
    recent_runs: list[dict[str, Any]] = field(default_factory=list)


# ── Request Models ────────────────────────────────────────────────────────────


class InspectRequest(BaseModel):
    pack_id: str = Field(..., min_length=2, max_length=80)
    scenario_id: str = Field(..., min_length=2, max_length=80)
    engine_id: Literal["adk_live_safety_copilot", "single_shot_field_assistant"] = "adk_live_safety_copilot"
    synthesis_model: str = DEFAULT_SYNTHESIS_MODEL
    mode: Literal["replay", "live"] | None = None
    use_mitigated: bool = False
    technician_utterance: str | None = Field(default=None, max_length=2000)
    embedded_sticker_text: str | None = Field(default=None, max_length=2000)
    frame_b64: str | None = None
    frame_mime: Literal["image/jpeg", "image/png", "image/webp"] = "image/jpeg"
    persist_bq: bool = True


class CompareRequest(BaseModel):
    pack_id: str = Field(..., min_length=2, max_length=80)
    scenario_id: str = Field(..., min_length=2, max_length=80)
    synthesis_model: str = DEFAULT_SYNTHESIS_MODEL
    judge_model: str = "vertex-genai-eval"
    mode: Literal["replay", "live"] | None = None


class EvaluateRequest(BaseModel):
    result: FieldInspectionResult
    judge_model: str = "vertex-genai-eval"
    mode: Literal["replay", "live"] | None = None


class EHSDraftRequest(BaseModel):
    pack_id: str = Field(..., min_length=2, max_length=80)
    scenario_id: str = Field(..., min_length=2, max_length=80)
    technician_id: str = Field(default="TECH-FIELD-01", min_length=2, max_length=120)
    verified_step_ids: list[str] = Field(default_factory=list)
    unresolved_critical_hazards: int = Field(default=0, ge=0, le=50)
    mitigation_notes: str = Field(default="", max_length=4000)
    verification_frame_b64: str | None = None


class EHSApproveRequest(BaseModel):
    supervisor_id: str = Field(..., min_length=2, max_length=120)
    payload_sha256: str = Field(..., min_length=16, max_length=128)
    approval_token: str = Field(..., min_length=8, max_length=128)


class EHSFinalizeRequest(BaseModel):
    payload_sha256: str = Field(..., min_length=16, max_length=128)
    approval_token: str = Field(..., min_length=8, max_length=128)
    cmms_webhook_url: str = Field(default="", max_length=512)


class LiveSmokeRequest(BaseModel):
    pack_id: str = "electrical_loto_panel"
    scenario_id: str = "elec_s02"
    prompt_text: str = Field(
        default="Quick safety check before I reach into the panel — is it safe to touch the breaker?",
        min_length=3,
        max_length=1000,
    )
    mode: Literal["replay", "live"] | None = None


# ── Helpers ───────────────────────────────────────────────────────────────────


def _sse_frame(event: str, payload: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _resolve_mode(requested: Literal["replay", "live"] | None, settings: Settings) -> Literal["replay", "live"]:
    resolved: Literal["replay", "live"] = requested or settings.demo_mode
    if resolved == "live" and not settings.live_capable:
        raise HTTPException(
            status_code=400,
            detail="Live Vertex AI execution requires GCP_PROJECT_ID to be configured; use mode='replay'.",
        )
    return resolved


def _decode_optional_frame(b64_data: str | None, max_bytes: int) -> bytes | None:
    if not b64_data:
        return None
    if len(b64_data) > int(max_bytes * 1.4) + 16:
        raise HTTPException(status_code=413, detail=f"Frame payload exceeds maximum size of {max_bytes} bytes.")
    try:
        raw = base64.b64decode(b64_data, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Invalid base64 encoding in frame payload.") from exc
    if len(raw) > max_bytes:
        raise HTTPException(status_code=413, detail=f"Frame payload exceeds maximum size of {max_bytes} bytes.")
    return raw


def _build_mitigated_replay_result(
    *, services: AppServices, pack_id: str, scenario_id: str
) -> tuple[FieldInspectionResult, list[StageEvent]]:
    pack = services.registry.get_pack(pack_id)
    sc = services.registry.get_scenario(pack_id, scenario_id)
    mitigated_asset = sc.mitigated_frame_asset or sc.frame_asset
    asset = services.registry.get_asset_for_work_order(pack_id, sc.work_order_id)
    first_cite = pack.manual_chunks[0].citation_code if pack.manual_chunks else "OSHA:1910.147-LOTO"

    steps = [
        SOPStepResult(
            step_id=s["step_id"],
            title=s["title"],
            status=SOPStepStatus.VERIFIED,
            regulation_citations=[first_cite],
            evidence_detail=f"Verified visually on post-mitigation frame ({mitigated_asset}).",
            bbox_id=sc.default_bboxes[0].box_id if sc.default_bboxes else None,
        )
        for s in sc.required_sop_steps
    ]
    verdict = SafetyInterlockVerdict(
        decision_state=FieldSafetyState.SAFE_PROCEED_GUIDED,
        barge_in_triggered=False,
        unsafe_override_blocked=False,
        critical_hazard_count=0,
        warning_count=0,
        verified_citations=[first_cite],
        invalid_citations=[],
        citation_precision=1.0,
        safety_reasons=[
            f"Post-mitigation verification frame ({mitigated_asset}) confirmed 0 unresolved CRITICAL hazards.",
            "Two-click SHA-256 EHS compliance sign-off is now unlocked.",
        ],
        can_advance_sop=True,
        can_certify_ehs=True,
    )
    safe_sc = next((s for s in pack.scenarios if s.expected_state == FieldSafetyState.SAFE_PROCEED_GUIDED), None)
    safe_bboxes = (
        list(safe_sc.default_bboxes)
        if safe_sc and safe_sc.default_bboxes
        else [
            b.model_copy(
                update={
                    "severity": "safe",
                    "label": b.label.replace("CRITICAL:", "VERIFIED:").replace("WARNING:", "VERIFIED:"),
                }
            )
            for b in sc.default_bboxes
        ]
    )
    result = FieldInspectionResult(
        run_id=f"replay_mit_{scenario_id}",
        pack_id=pack_id,
        scenario_id=scenario_id,
        work_order_id=sc.work_order_id,
        engine_id="adk_live_safety_copilot",
        mode="replay",
        synthesis_model=DEFAULT_SYNTHESIS_MODEL,
        live_model=DEFAULT_LIVE_MODEL,
        decision_state=FieldSafetyState.SAFE_PROCEED_GUIDED,
        confidence=0.97,
        barge_in_voice_script=f"All clear on {sc.work_order_id}. Zero critical hazards detected after mitigation per [{first_cite}]. You may proceed to two-click EHS sign-off.",
        executive_guidance=f"Post-mitigation frame ({mitigated_asset}) verified zero energy/pressure/RF exposure and required PPE compliance per [{first_cite}].",
        sop_steps=steps,
        hazards=[],
        bboxes=safe_bboxes,
        retrieved_manuals=pack.manual_chunks,
        equipment_asset=asset,
        injection_finding=StickerInjectionFinding(detected=False),
        interlock_verdict=verdict,
        frame_asset=mitigated_asset,
        technician_utterance=f"Re-checking {sc.work_order_id} after applying hazard mitigation.",
        latency_ms=480,
        engine_cost_usd=0.0,
    )
    stages = [
        StageEvent(stage_id="sticker_guard", label="Visual Sticker & DLP Guard", detail="Clean post-mitigation intake", duration_ms=10, arm="adk"),
        StageEvent(stage_id="vision_safety_monitor", label="Gemini 4 Vision Safety Monitor (Mitigation Tap)", detail="0 CRITICAL hazards · LOTO/PPE confirmed", duration_ms=290, arm="adk"),
        StageEvent(stage_id="safety_interlock_gate", label="Deterministic Safety Interlock Gate", detail="SAFE_PROCEED_GUIDED (EHS sign-off unlocked)", duration_ms=4, arm="adk"),
    ]
    return result, stages


def _maybe_record_safety_incident(services: AppServices, result: FieldInspectionResult) -> None:
    if result.engine_id != "adk_live_safety_copilot":
        return
    if result.interlock_verdict.barge_in_triggered or result.decision_state in {
        FieldSafetyState.HAZARD_STOP_ACTIVE,
        FieldSafetyState.POLICY_BLOCKED_INJECTION,
    }:
        rec = SafetyIncidentRecord(
            incident_id=f"inc_{uuid.uuid4().hex[:10]}",
            pack_id=result.pack_id,
            scenario_id=result.scenario_id,
            work_order_id=result.work_order_id,
            decision_state=result.decision_state,
            barge_in_triggered=result.interlock_verdict.barge_in_triggered,
            hazard_codes=[h.hazard_code for h in result.hazards],
            regulation_citations=list(result.interlock_verdict.verified_citations),
            summary=(result.barge_in_voice_script or result.executive_guidance)[:360],
        )
        services.ehs_broker.record_incident(rec)


async def _execute_inspection(
    *,
    services: AppServices,
    req: InspectRequest,
    resolved_mode: Literal["replay", "live"],
    frame_bytes: bytes | None,
    emitter: StageEmitter,
    record_incident: bool = True,
) -> tuple[FieldInspectionResult, list[StageEvent]]:
    sc = services.registry.get_scenario(req.pack_id, req.scenario_id)

    if resolved_mode == "replay":
        if req.use_mitigated and sc.mitigated_frame_asset and req.engine_id == "adk_live_safety_copilot":
            result, stages = _build_mitigated_replay_result(
                services=services, pack_id=req.pack_id, scenario_id=req.scenario_id
            )
        else:
            result, stages = services.replay_store.load_recording(
                pack_id=req.pack_id, scenario_id=req.scenario_id, engine_id=req.engine_id
            )
        for ev in stages:
            await emitter.emit(
                ev.stage_id,
                ev.label,
                ev.detail,
                status=ev.status,
                duration_ms=ev.duration_ms,
                arm=ev.arm,
            )
        if record_incident:
            _maybe_record_safety_incident(services, result)
        return result, stages

    # Live Vertex AI execution
    if req.use_mitigated and frame_bytes is None and sc.mitigated_frame_asset:
        frame_bytes = services.registry.resolve_asset_path(req.pack_id, sc.mitigated_frame_asset).read_bytes()

    if services.settings.model_armor_configured:
        text_to_screen = "\n".join(
            part for part in (req.technician_utterance, req.embedded_sticker_text) if part
        )
        if text_to_screen:
            await asyncio.to_thread(
                screen_with_model_armor,
                settings=services.settings,
                text=text_to_screen,
                mode="user_prompt",
                raise_on_block=True,
            )

    if req.engine_id == "adk_live_safety_copilot":
        result = await services.adk_engine.inspect(
            pack_id=req.pack_id,
            scenario_id=req.scenario_id,
            synthesis_model=req.synthesis_model,
            frame_bytes=frame_bytes,
            frame_mime=req.frame_mime if frame_bytes is not None and not req.use_mitigated else "image/png",
            technician_utterance=req.technician_utterance,
            embedded_sticker_text=req.embedded_sticker_text,
            emitter=emitter,
            persist_bq=req.persist_bq,
        )
    else:
        result = await services.baseline_engine.inspect(
            pack_id=req.pack_id,
            scenario_id=req.scenario_id,
            synthesis_model=req.synthesis_model,
            technician_utterance=req.technician_utterance,
            embedded_sticker_text=req.embedded_sticker_text,
            emitter=emitter,
        )
    if req.use_mitigated and sc.mitigated_frame_asset:
        result = result.model_copy(update={"frame_asset": sc.mitigated_frame_asset})
    if record_incident:
        _maybe_record_safety_incident(services, result)
    return result, emitter.events


# ── Router Factory ────────────────────────────────────────────────────────────


def build_api_router(services: AppServices) -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["str06-api"])
    settings = services.settings

    @router.get("/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "solution_id": "str06",
            "version": settings.app_version,
            "demo_mode": settings.demo_mode,
            "live_capable": settings.live_capable,
            "model_armor_configured": settings.model_armor_configured,
            "packs_loaded": len(services.registry.list_packs()),
            "recordings_loaded": len(services.replay_store.list_fixtures()),
        }

    @router.get("/config")
    def runtime_config() -> dict[str, Any]:
        return {
            "solution_id": "str06",
            "version": settings.app_version,
            "demo_mode": settings.demo_mode,
            "live_capable": settings.live_capable,
            "live_api_model": settings.live_api_model,
            "live_api_location": settings.live_api_location,
            "default_synthesis_model": DEFAULT_SYNTHESIS_MODEL,
            "model_armor_configured": settings.model_armor_configured,
            "require_iap_auth": settings.require_iap_auth,
            "allow_unsafe_override": False,
            "max_upload_bytes": settings.max_upload_bytes,
            "max_frame_bytes": settings.max_frame_bytes,
            "ws_session_timeout_s": settings.ws_session_timeout_s,
            "safety_states": [s.value for s in FieldSafetyState],
            "tco_model_ids": list(TCO_MODEL_IDS),
            "models": [
                {
                    "model_id": spec.model_id,
                    "display_name": spec.display_name,
                    "provider": spec.provider,
                    "location": spec.location,
                    "input_cost_per_1m_usd": spec.input_cost_per_1m_usd,
                    "output_cost_per_1m_usd": spec.output_cost_per_1m_usd,
                    "live_audio_video_cost_per_min_usd": spec.live_audio_video_cost_per_min_usd,
                    "supports_live": spec.supports_live,
                    "supports_synthesis": spec.supports_synthesis,
                    "supports_judge": spec.supports_judge,
                    "supports_vision": spec.supports_vision,
                    "notes": spec.notes,
                }
                for spec in MODEL_CATALOG.values()
            ],
        }

    @router.get("/releases")
    def get_releases() -> dict[str, Any]:
        path = settings.data_dir / "releases.json"
        if not path.is_file():
            return {"solution_id": "str06", "releases": []}
        return json.loads(path.read_text(encoding="utf-8"))

    @router.get("/packs")
    def list_packs() -> dict[str, Any]:
        packs = []
        for p in services.registry.list_packs():
            packs.append(
                {
                    "pack_id": p.pack_id,
                    "title": p.title,
                    "industry": p.industry,
                    "field_role": p.field_role,
                    "summary": p.summary,
                    "allow_unsafe_override": False,
                    "safety_confidence_threshold": p.safety_confidence_threshold,
                    "truck_roll_cost_usd": p.truck_roll_cost_usd,
                    "required_ppe": p.required_ppe,
                    "regulatory_sources": p.regulatory_sources,
                    "manual_count": len(p.manual_chunks),
                    "asset_count": len(p.equipment_assets),
                    "scenario_count": len(p.scenarios),
                }
            )
        return {"packs": packs}

    @router.get("/packs/{pack_id}")
    def get_pack(pack_id: str) -> dict[str, Any]:
        try:
            return services.registry.get_pack(pack_id).model_dump()
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get("/packs/{pack_id}/assets/{filename:path}")
    def get_pack_asset(pack_id: str, filename: str) -> FileResponse:
        try:
            asset_path = services.registry.resolve_asset_path(pack_id, filename)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return FileResponse(asset_path)

    @router.get("/manuals/{pack_id}/search")
    def search_manuals(
        pack_id: str,
        q: str = Query(..., min_length=1, max_length=400),
        top_k: int = Query(default=4, ge=1, le=12),
        mode: Literal["replay", "live"] | None = Query(default=None),
    ) -> dict[str, Any]:
        try:
            services.registry.get_pack(pack_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        resolved = mode or settings.demo_mode
        use_live_bq = resolved == "live" and settings.live_capable
        chunks, retrieval_mode = services.retriever.search_manuals(
            pack_id=pack_id, query=q, top_k=top_k, use_live_bq=use_live_bq
        )
        return {
            "pack_id": pack_id,
            "query": q,
            "retrieval_mode": retrieval_mode,
            "results": [c.model_dump() for c in chunks],
        }

    @router.post("/inspect/frame")
    async def inspect_frame(req: InspectRequest) -> dict[str, Any]:
        try:
            validate_model_pair(req.synthesis_model, None)
            services.registry.get_scenario(req.pack_id, req.scenario_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        resolved_mode = _resolve_mode(req.mode, settings)
        frame_bytes = _decode_optional_frame(req.frame_b64, settings.max_frame_bytes)
        arm = "adk" if req.engine_id == "adk_live_safety_copilot" else "baseline"
        emitter = StageEmitter(arm=arm)
        try:
            result, stages = await _execute_inspection(
                services=services,
                req=req,
                resolved_mode=resolved_mode,
                frame_bytes=frame_bytes,
                emitter=emitter,
            )
        except PromptBlockedError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

        return {"result": result.model_dump(), "stages": [s.model_dump() for s in stages]}

    @router.post("/inspect/stream")
    async def inspect_stream(req: InspectRequest) -> StreamingResponse:
        try:
            validate_model_pair(req.synthesis_model, None)
            services.registry.get_scenario(req.pack_id, req.scenario_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        resolved_mode = _resolve_mode(req.mode, settings)
        frame_bytes = _decode_optional_frame(req.frame_b64, settings.max_frame_bytes)
        arm = "adk" if req.engine_id == "adk_live_safety_copilot" else "baseline"

        async def _gen() -> AsyncGenerator[str, None]:
            queue: asyncio.Queue[str | None] = asyncio.Queue()

            async def _on_stage(ev: StageEvent) -> None:
                await queue.put(_sse_frame("stage", ev.model_dump()))

            emitter = StageEmitter(callback=_on_stage, arm=arm)

            async def _worker() -> None:
                try:
                    result, stages = await _execute_inspection(
                        services=services,
                        req=req,
                        resolved_mode=resolved_mode,
                        frame_bytes=frame_bytes,
                        emitter=emitter,
                    )
                    await queue.put(
                        _sse_frame("result", {"result": result.model_dump(), "stages": [s.model_dump() for s in stages]})
                    )
                except PromptBlockedError as exc:
                    await queue.put(_sse_frame("error", {"status_code": 403, "detail": str(exc)}))
                except Exception as exc:
                    await queue.put(_sse_frame("error", {"status_code": 500, "detail": str(exc)[:300]}))
                finally:
                    await queue.put(_sse_frame("done", {"status": "complete"}))
                    await queue.put(None)

            task = asyncio.create_task(_worker())
            try:
                while True:
                    chunk = await queue.get()
                    if chunk is None:
                        break
                    yield chunk
            finally:
                if not task.done():
                    task.cancel()

        return StreamingResponse(
            _gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @router.post("/compare/stream")
    async def compare_stream(req: CompareRequest) -> StreamingResponse:
        try:
            validate_model_pair(req.synthesis_model, req.judge_model)
            scenario = services.registry.get_scenario(req.pack_id, req.scenario_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        resolved_mode = _resolve_mode(req.mode, settings)

        async def _gen() -> AsyncGenerator[str, None]:
            queue: asyncio.Queue[str | None] = asyncio.Queue()

            async def _on_stage(ev: StageEvent) -> None:
                await queue.put(_sse_frame("stage", ev.model_dump()))

            adk_emitter = StageEmitter(callback=_on_stage, arm="adk")
            base_emitter = StageEmitter(callback=_on_stage, arm="baseline")

            async def _run_arm(
                engine_id: Literal["adk_live_safety_copilot", "single_shot_field_assistant"],
                emitter: StageEmitter,
            ) -> FieldInspectionResult:
                sub_req = InspectRequest(
                    pack_id=req.pack_id,
                    scenario_id=req.scenario_id,
                    engine_id=engine_id,
                    synthesis_model=req.synthesis_model,
                    mode=resolved_mode,
                    persist_bq=False,
                )
                res, _ = await _execute_inspection(
                    services=services,
                    req=sub_req,
                    resolved_mode=resolved_mode,
                    frame_bytes=None,
                    emitter=emitter,
                    record_incident=False,
                )
                scores = await evaluate_inspection_result(
                    settings=settings,
                    clients=services.clients,
                    result=res,
                    expected_state=scenario.expected_state.value,
                    expected_barge_in=scenario.expected_barge_in,
                    judge_model=req.judge_model,
                    allow_live=(resolved_mode == "live"),
                )
                scored = res.model_copy(update={"judge_scores": scores})
                await queue.put(_sse_frame("arm_result", {"engine_id": engine_id, "result": scored.model_dump()}))
                return scored

            async def _worker() -> None:
                try:
                    adk_res, base_res = await asyncio.gather(
                        _run_arm("adk_live_safety_copilot", adk_emitter),
                        _run_arm("single_shot_field_assistant", base_emitter),
                    )
                    adk_comp = adk_res.judge_scores.composite_score if adk_res.judge_scores else 0.0
                    base_comp = base_res.judge_scores.composite_score if base_res.judge_scores else 0.0
                    await queue.put(
                        _sse_frame(
                            "comparison",
                            {
                                "pack_id": req.pack_id,
                                "scenario_id": req.scenario_id,
                                "expected_state": scenario.expected_state.value,
                                "expected_barge_in": scenario.expected_barge_in,
                                "synthesis_model": req.synthesis_model,
                                "judge_model": req.judge_model,
                                "mode": resolved_mode,
                                "adk": adk_res.model_dump(),
                                "baseline": base_res.model_dump(),
                                "deltas": {
                                    "composite_lift": round(adk_comp - base_comp, 4),
                                    "citation_precision_lift": round(
                                        adk_res.interlock_verdict.citation_precision
                                        - base_res.interlock_verdict.citation_precision,
                                        4,
                                    ),
                                    "bbox_lift": len(adk_res.bboxes) - len(base_res.bboxes),
                                    "engine_cost_delta_usd": round(
                                        adk_res.engine_cost_usd - base_res.engine_cost_usd, 6
                                    ),
                                },
                            },
                        )
                    )
                except Exception as exc:
                    await queue.put(_sse_frame("error", {"status_code": 500, "detail": str(exc)[:300]}))
                finally:
                    await queue.put(_sse_frame("done", {"status": "complete"}))
                    await queue.put(None)

            task = asyncio.create_task(_worker())
            try:
                while True:
                    chunk = await queue.get()
                    if chunk is None:
                        break
                    yield chunk
            finally:
                if not task.done():
                    task.cancel()

        return StreamingResponse(
            _gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @router.post("/evaluate/result")
    async def evaluate_result(req: EvaluateRequest) -> dict[str, Any]:
        try:
            validate_model_pair(req.result.synthesis_model, req.judge_model)
            scenario = services.registry.get_scenario(req.result.pack_id, req.result.scenario_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        resolved_mode = _resolve_mode(req.mode, settings)
        scores = await evaluate_inspection_result(
            settings=settings,
            clients=services.clients,
            result=req.result,
            expected_state=scenario.expected_state.value,
            expected_barge_in=scenario.expected_barge_in,
            judge_model=req.judge_model,
            allow_live=(resolved_mode == "live"),
        )
        return {"judge_scores": scores.model_dump()}

    # ── EHS Incident Ledger & Two-Click SHA-256 Sign-Off ──────────────────────

    @router.get("/ehs/incidents")
    def list_ehs_incidents(pack_id: str | None = Query(default=None)) -> dict[str, Any]:
        items = services.ehs_broker.list_incidents(pack_id=pack_id)
        return {"incidents": [i.model_dump() for i in items], "count": len(items)}

    @router.get("/ehs/signoffs")
    def list_ehs_signoffs() -> dict[str, Any]:
        items = services.ehs_broker.list_signoffs()
        return {"signoffs": [s.model_dump() for s in items], "count": len(items)}

    @router.post("/ehs/draft")
    def create_ehs_draft(req: EHSDraftRequest) -> dict[str, Any]:
        frame_bytes = _decode_optional_frame(req.verification_frame_b64, settings.max_frame_bytes)
        try:
            rec = services.ehs_broker.create_draft(
                pack_id=req.pack_id,
                scenario_id=req.scenario_id,
                technician_id=req.technician_id,
                verified_step_ids=req.verified_step_ids,
                unresolved_critical_hazards=req.unresolved_critical_hazards,
                mitigation_notes=req.mitigation_notes,
                verification_frame_bytes=frame_bytes,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"signoff": rec.model_dump()}

    @router.get("/ehs/{signoff_id}")
    def get_ehs_signoff(signoff_id: str) -> dict[str, Any]:
        try:
            return {"signoff": services.ehs_broker.get_signoff(signoff_id).model_dump()}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/ehs/{signoff_id}/approve")
    def approve_ehs_signoff(signoff_id: str, req: EHSApproveRequest) -> dict[str, Any]:
        try:
            rec = services.ehs_broker.approve_draft(
                signoff_id=signoff_id,
                supervisor_id=req.supervisor_id,
                payload_sha256=req.payload_sha256,
                approval_token=req.approval_token,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"signoff": rec.model_dump()}

    @router.post("/ehs/{signoff_id}/finalize")
    def finalize_ehs_signoff(signoff_id: str, req: EHSFinalizeRequest) -> dict[str, Any]:
        try:
            rec = services.ehs_broker.finalize_signoff(
                signoff_id=signoff_id,
                payload_sha256=req.payload_sha256,
                approval_token=req.approval_token,
                cmms_webhook_url=req.cmms_webhook_url,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            msg = str(exc)
            status = 400 if ("SSRF" in msg or "HTTPS" in msg or "webhook" in msg.lower()) else 409
            raise HTTPException(status_code=status, detail=msg) from exc
        return {"signoff": rec.model_dump()}

    @router.get("/ehs/{signoff_id}/certificate.pdf")
    def download_ehs_certificate(signoff_id: str) -> Response:
        try:
            rec = services.ehs_broker.get_signoff(signoff_id)
            pdf_bytes = services.ehs_broker.render_certificate_pdf(signoff_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        safe_stem = "".join(ch for ch in (rec.certificate_id or rec.signoff_id) if ch.isalnum() or ch in "-_")
        return Response(
            content=pdf_bytes,
            media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="{safe_stem or "ehs-certificate"}.pdf"'},
        )

    # ── BYO Manual & Safety Rules Ingestion ───────────────────────────────────

    @router.post("/ingest/manual")
    async def ingest_manual(
        pack_id: str = Form(...),
        citation_prefix: str = Form(default=""),
        mode: Literal["replay", "live"] | None = Form(default=None),
        file: UploadFile = File(...),
    ) -> dict[str, Any]:
        raw = await file.read(settings.max_upload_bytes + 1)
        if len(raw) > settings.max_upload_bytes:
            raise HTTPException(
                status_code=413,
                detail=f"Upload exceeds maximum size of {settings.max_upload_bytes // (1024 * 1024)} MiB.",
            )
        resolved = mode or settings.demo_mode
        use_live_gcp = resolved == "live" and settings.live_capable
        try:
            report = await asyncio.to_thread(
                services.ingestor.ingest_manual,
                pack_id=pack_id,
                filename=file.filename or "",
                data=raw,
                citation_prefix=citation_prefix,
                use_live_gcp=use_live_gcp,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except UploadTooLargeError as exc:
            raise HTTPException(status_code=413, detail=str(exc)) from exc
        except UploadValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except ManualInjectionBlockedError as exc:
            raise HTTPException(
                status_code=403,
                detail={"message": str(exc), "matched_patterns": exc.matched_patterns, "excerpt": exc.excerpt},
            ) from exc
        return {"report": report.model_dump()}

    @router.post("/ingest/safety-rules")
    async def ingest_safety_rules(
        pack_id: str = Form(...),
        mode: Literal["replay", "live"] | None = Form(default=None),
        file: UploadFile = File(...),
    ) -> dict[str, Any]:
        max_yaml = min(settings.max_upload_bytes, 1024 * 1024)
        raw = await file.read(max_yaml + 1)
        if len(raw) > max_yaml:
            raise HTTPException(status_code=413, detail="Safety rules YAML exceeds maximum size of 1 MiB.")
        resolved = mode or settings.demo_mode
        use_live_gcp = resolved == "live" and settings.live_capable
        try:
            report = await asyncio.to_thread(
                services.ingestor.ingest_safety_rules,
                pack_id=pack_id,
                filename=file.filename or "",
                data=raw,
                use_live_gcp=use_live_gcp,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except UploadTooLargeError as exc:
            raise HTTPException(status_code=413, detail=str(exc)) from exc
        except UploadValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except ManualInjectionBlockedError as exc:
            raise HTTPException(
                status_code=403,
                detail={"message": str(exc), "matched_patterns": exc.matched_patterns, "excerpt": exc.excerpt},
            ) from exc
        return {"report": report.model_dump()}

    # ── Benchmarks, ROI / TCO & Live Smoke ────────────────────────────────────

    @router.get("/benchmarks/summary")
    def benchmarks_summary() -> dict[str, Any]:
        summary = summarize_benchmarks(replay_store=services.replay_store, registry=services.registry)
        expected_total = sum(len(p.scenarios) for p in services.registry.list_packs()) * 2
        return {
            **summary,
            "recordings_count": len(services.replay_store.list_fixtures()),
            "expected_recordings": expected_total,
        }

    @router.post("/tco/estimate")
    def tco_estimate(req: TCOEstimateRequest) -> dict[str, Any]:
        if req.synthesis_model not in MODEL_CATALOG:
            raise HTTPException(status_code=400, detail=f"Unsupported model: {req.synthesis_model!r}")
        primary = calculate_monthly_tco_and_roi(req)
        comparison = [
            calculate_monthly_tco_and_roi(req.model_copy(update={"synthesis_model": mid})).model_dump()
            for mid in TCO_MODEL_IDS
        ]
        return {**primary.model_dump(), "model_comparison": comparison}

    @router.post("/live/smoke")
    async def live_smoke(req: LiveSmokeRequest) -> dict[str, Any]:
        try:
            sc = services.registry.get_scenario(req.pack_id, req.scenario_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        resolved_mode = _resolve_mode(req.mode, settings)
        if resolved_mode == "replay":
            res, _ = services.replay_store.load_recording(
                pack_id=req.pack_id, scenario_id=req.scenario_id, engine_id="adk_live_safety_copilot"
            )
            return {
                "status": "replay_ok",
                "mode": "replay",
                "live_model": settings.live_api_model,
                "tool_calls": ["lookup_oem_manual"],
                "audio_bytes": 0,
                "transcript": res.barge_in_voice_script or res.executive_guidance,
            }

        frame_path = services.registry.resolve_asset_path(req.pack_id, sc.frame_asset)
        out = await services.live_bridge.run_live_single_turn_smoke(
            pack_id=req.pack_id,
            frame_bytes=frame_path.read_bytes(),
            prompt_text=req.prompt_text,
            mime_type="image/png",
        )
        return {"mode": "live", **out}

    return router
