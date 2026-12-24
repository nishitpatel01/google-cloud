"""FastAPI HTTP & SSE Runtime for STR-10 Automated Visual Defect QC & Retail Shelf Analytics."""

from __future__ import annotations

import asyncio
import json
import logging
import os
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from typing import Any, Literal

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

from app.core.config import (
    DEFAULT_EMBEDDING_MODEL,
    DEFAULT_EVAL_AUTORATER_MODEL,
    DEFAULT_SYNTHESIS_MODEL,
    MODEL_CATALOG,
    TCO_MODEL_IDS,
    Settings,
    resolve_eval_autorater,
    validate_model_pair,
)
from app.core.gcp_clients import GCPClientPool
from app.core.models import (
    QCDispositionState,
    QCInspectionResult,
    QCRunSummary,
    StageEvent,
    TCOEstimateRequest,
)
from app.core.pricing import calculate_monthly_tco_and_roi
from app.core.security import PromptBlockedError, screen_with_model_armor
from app.core.stage_emitter import StageEmitter
from app.engines.adk_qc_pipeline import ADKQCPipeline
from app.engines.capa_broker import CAPABroker, CAPAConflictError
from app.engines.replay import ReplayStore
from app.engines.single_shot_baseline import SingleShotVisionBaseline
from app.engines.spc_analytics import SPCAnalyticsEngine
from app.engines.spec_retriever import SpecRetriever
from app.engines.vision_client import CloudVisionClient
from app.evaluation.judge import evaluate_inspection_result
from app.evaluation.leaderboard import summarize_benchmarks
from app.ingestion.qc_ingestor import (
    BYOQCIngestor,
    IngestInjectionBlockedError,
    UploadTooLargeError,
    UploadValidationError,
)
from app.packs.loader import PackRegistry

logger = logging.getLogger(__name__)

_IMAGE_MEDIA_TYPES: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}

_SSE_HEADERS: dict[str, str] = {
    "Cache-Control": "no-cache",
    "X-Accel-Buffering": "no",
}


@dataclass
class AppServices:
    settings: Settings
    registry: PackRegistry
    clients: GCPClientPool
    vision_client: CloudVisionClient
    retriever: SpecRetriever
    adk_engine: ADKQCPipeline
    baseline_engine: SingleShotVisionBaseline
    spc_engine: SPCAnalyticsEngine
    broker: CAPABroker
    replay_store: ReplayStore
    ingestor: BYOQCIngestor
    recent_runs: list[dict[str, Any]] = field(default_factory=list)


# ── Request Models ────────────────────────────────────────────────────────────


class InspectRequest(BaseModel):
    pack_id: str = Field(..., min_length=2, max_length=80)
    scenario_id: str = Field(..., min_length=2, max_length=80)
    engine_id: Literal["adk_vision_qc_pipeline", "single_shot_vision_baseline"] = "adk_vision_qc_pipeline"
    synthesis_model: str = DEFAULT_SYNTHESIS_MODEL
    mode: Literal["replay", "live"] | None = None
    use_mitigated: bool = False
    operator_note: str | None = Field(default=None, max_length=2000)
    inspector_prompt: str | None = Field(default=None, max_length=1000)
    persist_bq: bool = False
    publish_pubsub: bool = False


class BatchInspectRequest(BaseModel):
    pack_id: str = Field(..., min_length=2, max_length=80)
    scenario_ids: list[str] = Field(default_factory=list, max_length=20)
    synthesis_model: str = DEFAULT_SYNTHESIS_MODEL
    mode: Literal["replay", "live"] | None = None
    record_runs: bool = False


class CompareRequest(BaseModel):
    pack_id: str = Field(..., min_length=2, max_length=80)
    scenario_id: str = Field(..., min_length=2, max_length=80)
    synthesis_model: str = DEFAULT_SYNTHESIS_MODEL
    judge_model: str = "vertex-genai-eval"
    mode: Literal["replay", "live"] | None = None
    use_mitigated: bool = False


class EvaluateRequest(BaseModel):
    result: QCInspectionResult
    judge_model: str = "vertex-genai-eval"
    mode: Literal["replay", "live"] | None = None


class CAPADraftRequest(BaseModel):
    run_id: str = Field(..., min_length=2, max_length=80)
    pack_id: str = Field(..., min_length=2, max_length=80)
    scenario_id: str = Field(..., min_length=2, max_length=80)
    lot_id: str = Field(default="LOT-UNSPECIFIED", max_length=64)
    original_state: QCDispositionState
    action: str = Field(..., min_length=2, max_length=48)
    operator_id: str = Field(default="QA-INSP-01", max_length=64)
    justification: str = Field(default="", max_length=2000)
    defect_codes: list[str] = Field(default_factory=list, max_length=30)


class CAPAApproveRequest(BaseModel):
    approver_id: str = Field(..., min_length=2, max_length=64)
    payload_sha256: str = Field(..., min_length=64, max_length=64)
    approval_token: str = Field(..., min_length=8, max_length=128)


class CAPADispatchRequest(BaseModel):
    payload_sha256: str = Field(..., min_length=64, max_length=64)
    approval_token: str = Field(..., min_length=8, max_length=128)
    webhook_url: str = Field(default="", max_length=512)


# ── Helpers ───────────────────────────────────────────────────────────────────


def _sse_frame(event_name: str, data: dict[str, Any]) -> str:
    return f"event: {event_name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _resolve_mode(requested: Literal["replay", "live"] | None, settings: Settings) -> Literal["replay", "live"]:
    if requested == "live":
        if not settings.live_capable:
            raise HTTPException(
                status_code=400,
                detail="Live mode requires GCP_PROJECT_ID to be configured on this server.",
            )
        return "live"
    if requested == "replay":
        return "replay"
    return "live" if (settings.demo_mode == "live" and settings.live_capable) else "replay"


def _to_run_summary(res: QCInspectionResult) -> QCRunSummary:
    return QCRunSummary(
        run_id=res.run_id,
        pack_id=res.pack_id,
        scenario_id=res.scenario_id,
        engine_id=res.engine_id,
        lot_id=res.lot_id,
        line_id=res.line_id,
        decision_state=res.decision_state,
        critical_count=res.verdict.critical_count,
        minor_count=res.verdict.minor_count,
        citation_precision=res.verdict.citation_precision,
        summary=res.executive_summary[:400],
        recorded_at=res.recorded_at,
    )


async def _screen_live_inputs(services: AppServices, note: str, prompt: str, *, resolved_mode: str) -> None:
    if resolved_mode != "live" or not services.settings.model_armor_configured:
        return
    combined = f"{prompt}\n{note}".strip()
    if not combined:
        return
    try:
        await asyncio.to_thread(
            screen_with_model_armor,
            settings=services.settings,
            text=combined,
            mode="user_prompt",
            raise_on_block=True,
        )
    except PromptBlockedError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        logger.warning("Model Armor request screening skipped (non-fatal): %s", exc)


async def _execute_inspection(
    services: AppServices,
    req: InspectRequest,
    *,
    resolved_mode: Literal["replay", "live"],
    emitter: StageEmitter | None = None,
    record_run: bool = True,
) -> tuple[QCInspectionResult, list[StageEvent]]:
    try:
        validate_model_pair(req.synthesis_model, None)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    try:
        sc = services.registry.get_scenario(req.pack_id, req.scenario_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    asset = sc.mitigated_image_asset if (req.use_mitigated and sc.mitigated_image_asset) else sc.image_asset
    uploaded = services.ingestor.get_uploaded_image(req.pack_id, asset)
    image_bytes = uploaded[0] if uploaded is not None else None

    em = emitter or StageEmitter(
        arm="adk" if req.engine_id == "adk_vision_qc_pipeline" else "baseline"
    )

    has_custom_override = (
        (req.operator_note is not None and req.operator_note != sc.operator_note)
        or (req.inspector_prompt is not None and req.inspector_prompt != sc.inspector_prompt)
    )

    if resolved_mode == "replay":
        if image_bytes is None and not has_custom_override:
            res, stages = services.replay_store.load_recording(
                pack_id=req.pack_id,
                scenario_id=req.scenario_id,
                engine_id=req.engine_id,
                use_mitigated=req.use_mitigated,
            )
            for ev in stages:
                await em.emit(
                    ev.stage_id,
                    ev.label,
                    ev.detail,
                    status=ev.status,
                    duration_ms=ev.duration_ms,
                    arm=ev.arm or None,
                )
        elif req.engine_id == "adk_vision_qc_pipeline":
            res = await services.adk_engine.inspect(
                pack_id=req.pack_id,
                scenario_id=req.scenario_id,
                synthesis_model=req.synthesis_model,
                use_mitigated=req.use_mitigated,
                operator_note=req.operator_note,
                inspector_prompt=req.inspector_prompt,
                image_bytes=image_bytes,
                use_live=False,
                persist_bq=False,
                publish_pubsub=False,
                emitter=em,
            )
        elif image_bytes is not None:
            from app.core.image_quality import assess_image_quality
            from app.core.models import CloudVisionResult, QCGateVerdict

            q = assess_image_quality(image_bytes)
            res = QCInspectionResult(
                run_id=f"replay_base_{req.scenario_id}",
                pack_id=req.pack_id,
                scenario_id=req.scenario_id,
                engine_id="single_shot_vision_baseline",
                mode="replay",
                synthesis_model=req.synthesis_model,
                image_asset=asset,
                lot_id=sc.lot_id,
                line_id=sc.line_id,
                decision_state=QCDispositionState.PASS,
                vision_source="none",
                quality_metrics=q,
                cloud_vision=CloudVisionResult(source="none"),
                verdict=QCGateVerdict(
                    decision_state=QCDispositionState.PASS,
                    quality_passed=True,
                    citation_precision=0.0,
                    reasons=["Baseline offline fallback omits pre-gate, OCR, eCFR RAG, and deterministic QC gate."],
                    can_draft_capa=False,
                ),
                executive_summary="Single-shot vision fallback returning an ungrounded PASS for uploaded BYO frame.",
                latency_ms=420,
                engine_cost_usd=0.0021,
            )
            await em.emit(
                "single_shot_vision",
                "Single-Shot Vision Baseline (Offline Fallback)",
                "No pre-gate · No Cloud Vision OCR · No eCFR RAG",
                duration_ms=420,
                arm="baseline",
            )
        else:
            res, stages = services.replay_store.load_recording(
                pack_id=req.pack_id,
                scenario_id=req.scenario_id,
                engine_id="single_shot_vision_baseline",
                use_mitigated=req.use_mitigated,
            )
            for ev in stages:
                await em.emit(ev.stage_id, ev.label, ev.detail, status=ev.status, duration_ms=ev.duration_ms)
    else:
        await _screen_live_inputs(
            services,
            req.operator_note if req.operator_note is not None else sc.operator_note,
            req.inspector_prompt if req.inspector_prompt is not None else sc.inspector_prompt,
            resolved_mode=resolved_mode,
        )
        if req.engine_id == "adk_vision_qc_pipeline":
            res = await services.adk_engine.inspect(
                pack_id=req.pack_id,
                scenario_id=req.scenario_id,
                synthesis_model=req.synthesis_model,
                use_mitigated=req.use_mitigated,
                operator_note=req.operator_note,
                inspector_prompt=req.inspector_prompt,
                image_bytes=image_bytes,
                use_live=True,
                persist_bq=req.persist_bq,
                publish_pubsub=req.publish_pubsub,
                emitter=em,
            )
        else:
            res = await services.baseline_engine.inspect(
                pack_id=req.pack_id,
                scenario_id=req.scenario_id,
                synthesis_model=req.synthesis_model,
                use_mitigated=req.use_mitigated,
                operator_note=req.operator_note,
                inspector_prompt=req.inspector_prompt,
                image_bytes=image_bytes,
                emitter=em,
            )

    if record_run:
        await asyncio.to_thread(services.broker.record_run, _to_run_summary(res))
        services.recent_runs.insert(
            0,
            {
                "run_id": res.run_id,
                "pack_id": res.pack_id,
                "scenario_id": res.scenario_id,
                "decision_state": res.decision_state.value,
                "recorded_at": res.recorded_at,
            },
        )
        del services.recent_runs[50:]

    return res, em.events


# ── Router Factory ────────────────────────────────────────────────────────────


def build_api_router(services: AppServices) -> APIRouter:
    router = APIRouter(prefix="/api/v1")

    @router.get("/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "solution_id": "str10",
            "version": services.settings.app_version,
            "demo_mode": services.settings.demo_mode,
            "live_capable": services.settings.live_capable,
            "packs_loaded": len(services.registry.list_packs()),
            "fixtures_loaded": len(services.replay_store.list_fixtures()),
        }

    @router.get("/config")
    async def get_config() -> dict[str, Any]:
        cfg = services.settings
        models = [
            {
                "model_id": m.model_id,
                "display_name": m.display_name,
                "provider": m.provider,
                "location": m.location,
                "input_cost_per_1m_usd": m.input_cost_per_1m_usd,
                "output_cost_per_1m_usd": m.output_cost_per_1m_usd,
                "supports_synthesis": m.supports_synthesis,
                "supports_judge": m.supports_judge,
                "supports_vision": m.supports_vision,
                "notes": m.notes,
            }
            for m in MODEL_CATALOG.values()
        ]
        return {
            "solution_id": "str10",
            "solution_name": "Automated Visual Defect QC & Retail Shelf Analytics Pipeline",
            "version": cfg.app_version,
            "demo_mode": cfg.demo_mode,
            "live_capable": cfg.live_capable,
            "model_armor_configured": cfg.model_armor_configured,
            "enable_dataflow_tier2": cfg.enable_dataflow_tier2,
            "allow_critical_auto_pass": False,
            "default_synthesis_model": DEFAULT_SYNTHESIS_MODEL,
            "default_eval_autorater_model": DEFAULT_EVAL_AUTORATER_MODEL,
            "default_embedding_model": DEFAULT_EMBEDDING_MODEL,
            "tco_model_ids": list(TCO_MODEL_IDS),
            "models": models,
            "max_upload_bytes": cfg.max_upload_bytes,
            "require_iap_auth": cfg.require_iap_auth,
        }

    @router.get("/releases")
    async def get_releases() -> dict[str, Any]:
        rel_path = services.settings.data_dir / "releases.json"
        if not rel_path.is_file():
            return {"solution_id": "str10", "releases": []}
        return json.loads(rel_path.read_text(encoding="utf-8"))

    @router.get("/packs")
    async def list_packs() -> dict[str, Any]:
        packs = []
        for p in services.registry.list_packs():
            packs.append(
                {
                    "pack_id": p.pack_id,
                    "title": p.title,
                    "industry": p.industry,
                    "facility_label": p.facility_label,
                    "summary": p.summary,
                    "allow_critical_auto_pass": False,
                    "confidence_threshold": p.confidence_threshold,
                    "aql_minor_limit": p.aql_minor_limit,
                    "regulatory_sources": p.regulatory_sources,
                    "avg_scrap_cost_usd": p.avg_scrap_cost_usd,
                    "unit_value_usd": p.unit_value_usd,
                    "taxonomy_count": len(p.defect_taxonomy),
                    "spec_count": len(p.spec_chunks),
                    "scenario_count": len(p.scenarios),
                }
            )
        return {"packs": packs}

    @router.get("/packs/{pack_id}")
    async def get_pack(pack_id: str) -> dict[str, Any]:
        try:
            pack = services.registry.get_pack(pack_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"pack": pack.model_dump()}

    @router.get("/packs/{pack_id}/scenarios/{scenario_id}")
    async def get_scenario(pack_id: str, scenario_id: str) -> dict[str, Any]:
        try:
            pack = services.registry.get_pack(pack_id)
            sc = services.registry.get_scenario(pack_id, scenario_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {
            "pack_id": pack.pack_id,
            "scenario": sc.model_dump(),
            "quality_thresholds": pack.quality_thresholds.model_dump(),
            "defect_taxonomy": [t.model_dump() for t in pack.defect_taxonomy],
        }

    @router.get("/packs/{pack_id}/assets/{filename:path}")
    async def get_pack_asset(pack_id: str, filename: str) -> Response:
        cleaned = (filename or "").replace("\\", "/").strip()
        if not cleaned or "\x00" in cleaned or cleaned.startswith("/") or ".." in cleaned.split("/"):
            raise HTTPException(status_code=400, detail="Invalid asset path.")
        _, ext = os.path.splitext(cleaned.lower())
        media_type = _IMAGE_MEDIA_TYPES.get(ext)
        if not media_type:
            raise HTTPException(status_code=400, detail="Only PNG, JPEG, and WEBP image assets are served.")

        uploaded = services.ingestor.get_uploaded_image(pack_id, cleaned)
        if uploaded is not None:
            raw_bytes, up_mime = uploaded
            return Response(
                content=raw_bytes,
                media_type=up_mime,
                headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=300"},
            )

        try:
            path = services.registry.resolve_pack_file(pack_id, cleaned)
        except (KeyError, FileNotFoundError) as exc:
            raise HTTPException(status_code=404, detail="Image asset not found.") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        return Response(
            content=path.read_bytes(),
            media_type=media_type,
            headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=300"},
        )

    @router.get("/specs/search")
    async def search_specs(
        pack_id: str = Query(..., min_length=2, max_length=80),
        q: str = Query(..., min_length=1, max_length=400),
        top_k: int = Query(default=4, ge=1, le=12),
        mode: Literal["replay", "live"] | None = Query(default=None),
    ) -> dict[str, Any]:
        resolved = _resolve_mode(mode, services.settings)
        try:
            chunks, src = await asyncio.to_thread(
                services.retriever.search_specs,
                pack_id=pack_id,
                query=q,
                top_k=top_k,
                use_live_bq=(resolved == "live"),
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {
            "pack_id": pack_id,
            "query": q,
            "source": src,
            "chunks": [c.model_dump() for c in chunks],
        }

    # ── Inspection, Batch & Comparison (REST + SSE) ───────────────────────────

    @router.post("/inspect")
    async def inspect_once(req: InspectRequest) -> dict[str, Any]:
        resolved = _resolve_mode(req.mode, services.settings)
        result, stages = await _execute_inspection(services, req, resolved_mode=resolved, record_run=True)
        return {"result": result.model_dump(), "stages": [s.model_dump() for s in stages]}

    @router.post("/inspect/stream")
    async def inspect_stream(req: InspectRequest) -> StreamingResponse:
        resolved = _resolve_mode(req.mode, services.settings)
        try:
            validate_model_pair(req.synthesis_model, None)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        try:
            services.registry.get_scenario(req.pack_id, req.scenario_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        queue: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()

        async def _on_stage(ev: StageEvent) -> None:
            await queue.put(("stage", ev.model_dump()))

        async def _worker() -> None:
            try:
                arm = "adk" if req.engine_id == "adk_vision_qc_pipeline" else "baseline"
                em = StageEmitter(callback=_on_stage, arm=arm)
                result, _ = await _execute_inspection(
                    services,
                    req,
                    resolved_mode=resolved,
                    emitter=em,
                    record_run=True,
                )
                await queue.put(("result", result.model_dump()))
                await queue.put(
                    ("done", {"run_id": result.run_id, "decision_state": result.decision_state.value})
                )
            except HTTPException as exc:
                await queue.put(("error", {"status_code": exc.status_code, "detail": str(exc.detail)}))
            except Exception as exc:
                await queue.put(("error", {"status_code": 500, "detail": f"Inspection failed: {type(exc).__name__}"}))
            finally:
                await queue.put(None)

        async def _gen() -> AsyncGenerator[str, None]:
            task = asyncio.create_task(_worker())
            try:
                while True:
                    item = await queue.get()
                    if item is None:
                        break
                    yield _sse_frame(item[0], item[1])
            finally:
                if not task.done():
                    task.cancel()

        return StreamingResponse(_gen(), media_type="text/event-stream", headers=_SSE_HEADERS)

    @router.post("/batch/stream")
    async def batch_stream(req: BatchInspectRequest) -> StreamingResponse:
        resolved = _resolve_mode(req.mode, services.settings)
        try:
            validate_model_pair(req.synthesis_model, None)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        try:
            pack = services.registry.get_pack(req.pack_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        target_ids = list(req.scenario_ids) if req.scenario_ids else [s.scenario_id for s in pack.scenarios[:12]]
        for sid in target_ids:
            try:
                services.registry.get_scenario(req.pack_id, sid)
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc

        queue: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()

        async def _worker() -> None:
            counts: dict[str, int] = {}
            total_llm = 0.0
            total_vis = 0.0
            try:
                for idx, sid in enumerate(target_ids, start=1):
                    await queue.put(
                        ("item_started", {"index": idx, "total": len(target_ids), "scenario_id": sid})
                    )
                    ireq = InspectRequest(
                        pack_id=req.pack_id,
                        scenario_id=sid,
                        engine_id="adk_vision_qc_pipeline",
                        synthesis_model=req.synthesis_model,
                        mode=resolved,
                        persist_bq=False,
                        publish_pubsub=False,
                    )
                    res, _ = await _execute_inspection(
                        services, ireq, resolved_mode=resolved, record_run=req.record_runs
                    )
                    st = res.decision_state.value
                    counts[st] = counts.get(st, 0) + 1
                    total_llm += res.engine_cost_usd
                    total_vis += res.vision_cost_usd
                    await queue.put(
                        (
                            "item_result",
                            {
                                "index": idx,
                                "total": len(target_ids),
                                "run_id": res.run_id,
                                "scenario_id": sid,
                                "lot_id": res.lot_id,
                                "decision_state": st,
                                "critical_count": res.verdict.critical_count,
                                "minor_count": res.verdict.minor_count,
                                "citation_precision": res.verdict.citation_precision,
                                "engine_cost_usd": res.engine_cost_usd,
                                "vision_cost_usd": res.vision_cost_usd,
                                "latency_ms": res.latency_ms,
                            },
                        )
                    )
                await queue.put(
                    (
                        "batch_summary",
                        {
                            "pack_id": req.pack_id,
                            "total": len(target_ids),
                            "state_counts": counts,
                            "total_engine_cost_usd": round(total_llm, 6),
                            "total_vision_cost_usd": round(total_vis, 6),
                        },
                    )
                )
                await queue.put(("done", {"status": "completed", "total": len(target_ids)}))
            except Exception as exc:
                await queue.put(("error", {"status_code": 500, "detail": f"Batch failed: {type(exc).__name__}"}))
            finally:
                await queue.put(None)

        async def _gen() -> AsyncGenerator[str, None]:
            task = asyncio.create_task(_worker())
            try:
                while True:
                    item = await queue.get()
                    if item is None:
                        break
                    yield _sse_frame(item[0], item[1])
            finally:
                if not task.done():
                    task.cancel()

        return StreamingResponse(_gen(), media_type="text/event-stream", headers=_SSE_HEADERS)

    @router.post("/compare/stream")
    async def compare_stream(req: CompareRequest) -> StreamingResponse:
        try:
            validate_model_pair(req.synthesis_model, req.judge_model)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        resolved = _resolve_mode(req.mode, services.settings)
        try:
            scenario = services.registry.get_scenario(req.pack_id, req.scenario_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        queue: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()

        async def _on_stage(ev: StageEvent) -> None:
            await queue.put(("stage", ev.model_dump()))

        async def _worker() -> None:
            try:
                adk_req = InspectRequest(
                    pack_id=req.pack_id,
                    scenario_id=req.scenario_id,
                    engine_id="adk_vision_qc_pipeline",
                    synthesis_model=req.synthesis_model,
                    mode=resolved,
                    use_mitigated=req.use_mitigated,
                    persist_bq=False,
                    publish_pubsub=False,
                )
                base_req = InspectRequest(
                    pack_id=req.pack_id,
                    scenario_id=req.scenario_id,
                    engine_id="single_shot_vision_baseline",
                    synthesis_model=req.synthesis_model,
                    mode=resolved,
                    use_mitigated=req.use_mitigated,
                    persist_bq=False,
                    publish_pubsub=False,
                )
                # record_run=False keeps head-to-head comparisons from inflating the CAPA/run ledger.
                (adk_res, _), (base_res, _) = await asyncio.gather(
                    _execute_inspection(
                        services,
                        adk_req,
                        resolved_mode=resolved,
                        emitter=StageEmitter(_on_stage, arm="adk"),
                        record_run=False,
                    ),
                    _execute_inspection(
                        services,
                        base_req,
                        resolved_mode=resolved,
                        emitter=StageEmitter(_on_stage, arm="baseline"),
                        record_run=False,
                    ),
                )
                await queue.put(("adk_result", adk_res.model_dump()))
                await queue.put(("baseline_result", base_res.model_dump()))

                expected_state = (
                    QCDispositionState.PASS.value
                    if (req.use_mitigated and scenario.mitigated_image_asset)
                    else scenario.expected_state.value
                )
                expected_codes = [] if req.use_mitigated else list(scenario.expected_defect_codes)
                allow_live_eval = resolved == "live"
                adk_scores, base_scores = await asyncio.gather(
                    evaluate_inspection_result(
                        settings=services.settings,
                        clients=services.clients,
                        result=adk_res,
                        expected_state=expected_state,
                        expected_defect_codes=expected_codes,
                        judge_model=req.judge_model,
                        allow_live=allow_live_eval,
                    ),
                    evaluate_inspection_result(
                        settings=services.settings,
                        clients=services.clients,
                        result=base_res,
                        expected_state=expected_state,
                        expected_defect_codes=expected_codes,
                        judge_model=req.judge_model,
                        allow_live=allow_live_eval,
                    ),
                )
                await queue.put(("scores", {"adk": adk_scores.model_dump(), "baseline": base_scores.model_dump()}))
                await queue.put(
                    (
                        "comparison_summary",
                        {
                            "pack_id": req.pack_id,
                            "scenario_id": req.scenario_id,
                            "expected_state": expected_state,
                            "synthesis_model": req.synthesis_model,
                            "judge_model": req.judge_model,
                            "autorater_model": adk_scores.autorater_model
                            or resolve_eval_autorater(req.synthesis_model),
                            "composite_lift": round(adk_scores.composite_score - base_scores.composite_score, 4),
                            "citation_precision_lift": round(
                                adk_res.verdict.citation_precision - base_res.verdict.citation_precision, 4
                            ),
                            "adk_engine_cost_usd": adk_res.engine_cost_usd,
                            "baseline_engine_cost_usd": base_res.engine_cost_usd,
                            "adk_vision_cost_usd": adk_res.vision_cost_usd,
                            "judge_cost_usd": round(adk_scores.judge_cost_usd + base_scores.judge_cost_usd, 6),
                        },
                    )
                )
                await queue.put(("done", {"status": "completed"}))
            except HTTPException as exc:
                await queue.put(("error", {"status_code": exc.status_code, "detail": str(exc.detail)}))
            except Exception as exc:
                await queue.put(("error", {"status_code": 500, "detail": f"Comparison failed: {type(exc).__name__}"}))
            finally:
                await queue.put(None)

        async def _gen() -> AsyncGenerator[str, None]:
            task = asyncio.create_task(_worker())
            try:
                while True:
                    item = await queue.get()
                    if item is None:
                        break
                    yield _sse_frame(item[0], item[1])
            finally:
                if not task.done():
                    task.cancel()

        return StreamingResponse(_gen(), media_type="text/event-stream", headers=_SSE_HEADERS)

    @router.post("/evaluate/result")
    async def evaluate_result(req: EvaluateRequest) -> dict[str, Any]:
        try:
            validate_model_pair(req.result.synthesis_model, req.judge_model)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        resolved = _resolve_mode(req.mode, services.settings)
        expected_state = req.result.decision_state.value
        expected_codes: list[str] = []
        try:
            sc = services.registry.get_scenario(req.result.pack_id, req.result.scenario_id)
            expected_state = (
                QCDispositionState.PASS.value
                if (req.result.use_mitigated and sc.mitigated_image_asset)
                else sc.expected_state.value
            )
            expected_codes = [] if req.result.use_mitigated else list(sc.expected_defect_codes)
        except KeyError:
            pass
        scores = await evaluate_inspection_result(
            settings=services.settings,
            clients=services.clients,
            result=req.result,
            expected_state=expected_state,
            expected_defect_codes=expected_codes,
            judge_model=req.judge_model,
            allow_live=(resolved == "live"),
        )
        return {"scores": scores.model_dump()}

    # ── SPC & Pareto Analytics ────────────────────────────────────────────────

    @router.get("/spc/summary")
    async def get_spc_summary(
        pack_id: str = Query(..., min_length=2, max_length=80),
        mode: Literal["replay", "live"] | None = Query(default=None),
    ) -> dict[str, Any]:
        resolved = _resolve_mode(mode, services.settings)
        try:
            summary = await asyncio.to_thread(
                services.spc_engine.get_spc_summary,
                pack_id=pack_id,
                use_live_bq=(resolved == "live"),
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return summary.model_dump()

    # ── Two-Click SHA-256 CAPA / Override & Run Ledger ────────────────────────

    @router.get("/capa/runs")
    async def list_capa_runs(pack_id: str | None = Query(default=None)) -> dict[str, Any]:
        runs = await asyncio.to_thread(services.broker.list_runs, pack_id=pack_id)
        return {"runs": [r.model_dump() for r in runs]}

    @router.get("/capa/records")
    async def list_capa_records(pack_id: str | None = Query(default=None)) -> dict[str, Any]:
        records = await asyncio.to_thread(services.broker.list_records, pack_id=pack_id)
        return {"records": [r.model_dump() for r in records]}

    @router.get("/capa/{capa_id}")
    async def get_capa_record(capa_id: str) -> dict[str, Any]:
        try:
            rec = await asyncio.to_thread(services.broker.get_record, capa_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"record": rec.model_dump()}

    @router.post("/capa/draft")
    async def draft_capa(req: CAPADraftRequest) -> dict[str, Any]:
        try:
            rec = await asyncio.to_thread(
                services.broker.create_draft,
                run_id=req.run_id,
                pack_id=req.pack_id,
                scenario_id=req.scenario_id,
                lot_id=req.lot_id,
                original_state=req.original_state,
                action=req.action,
                operator_id=req.operator_id,
                justification=req.justification,
                defect_codes=req.defect_codes,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"record": rec.model_dump()}

    @router.post("/capa/{capa_id}/approve")
    async def approve_capa(capa_id: str, req: CAPAApproveRequest) -> dict[str, Any]:
        try:
            rec = await asyncio.to_thread(
                services.broker.approve_draft,
                capa_id=capa_id,
                approver_id=req.approver_id,
                payload_sha256=req.payload_sha256,
                approval_token=req.approval_token,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except CAPAConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"record": rec.model_dump()}

    @router.post("/capa/{capa_id}/dispatch")
    async def dispatch_capa(capa_id: str, req: CAPADispatchRequest) -> dict[str, Any]:
        try:
            rec = await asyncio.to_thread(
                services.broker.dispatch_draft,
                capa_id=capa_id,
                payload_sha256=req.payload_sha256,
                approval_token=req.approval_token,
                webhook_url=req.webhook_url,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except CAPAConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"record": rec.model_dump()}

    @router.get("/capa/{capa_id}/ncr.pdf")
    async def download_ncr_pdf(capa_id: str) -> Response:
        try:
            pdf_bytes = await asyncio.to_thread(services.broker.render_ncr_pdf, capa_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        safe_id = "".join(ch for ch in capa_id if ch.isalnum() or ch in ("-", "_"))[:40] or "ncr"
        return Response(
            content=pdf_bytes,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="ncr-{safe_id}.pdf"',
                "X-Content-Type-Options": "nosniff",
            },
        )

    # ── Sandboxed BYO Ingestion ───────────────────────────────────────────────

    @router.post("/ingest/image")
    async def ingest_image(
        pack_id: str = Form(...),
        file: UploadFile = File(...),
        title: str = Form(default=""),
        lot_id: str = Form(default=""),
        line_id: str = Form(default=""),
        operator_note: str = Form(default=""),
        inspector_prompt: str = Form(default=""),
        mode: Literal["replay", "live"] | None = Form(default=None),
    ) -> dict[str, Any]:
        resolved = _resolve_mode(mode, services.settings)
        data = await file.read(services.settings.max_upload_bytes + 1)
        try:
            report = await asyncio.to_thread(
                services.ingestor.ingest_image,
                pack_id=pack_id,
                filename=file.filename or "",
                data=data,
                title=title,
                lot_id=lot_id,
                line_id=line_id,
                operator_note=operator_note,
                inspector_prompt=inspector_prompt,
                use_live=(resolved == "live"),
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except UploadTooLargeError as exc:
            raise HTTPException(status_code=413, detail=str(exc)) from exc
        except UploadValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except (IngestInjectionBlockedError, PromptBlockedError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return report.model_dump()

    @router.post("/ingest/qc-rules")
    async def ingest_qc_rules(
        pack_id: str = Form(...),
        file: UploadFile = File(...),
        mode: Literal["replay", "live"] | None = Form(default=None),
    ) -> dict[str, Any]:
        resolved = _resolve_mode(mode, services.settings)
        data = await file.read(1024 * 1024 + 1)
        try:
            report = await asyncio.to_thread(
                services.ingestor.ingest_qc_rules,
                pack_id=pack_id,
                filename=file.filename or "",
                data=data,
                use_live=(resolved == "live"),
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except UploadTooLargeError as exc:
            raise HTTPException(status_code=413, detail=str(exc)) from exc
        except UploadValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except (IngestInjectionBlockedError, PromptBlockedError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return report.model_dump()

    @router.post("/ingest/spec")
    async def ingest_spec(
        pack_id: str = Form(...),
        file: UploadFile = File(...),
        citation_prefix: str = Form(default="BYO:SOP"),
        mode: Literal["replay", "live"] | None = Form(default=None),
    ) -> dict[str, Any]:
        resolved = _resolve_mode(mode, services.settings)
        data = await file.read(services.settings.max_upload_bytes + 1)
        try:
            report = await asyncio.to_thread(
                services.ingestor.ingest_spec,
                pack_id=pack_id,
                filename=file.filename or "",
                data=data,
                citation_prefix=citation_prefix,
                use_live=(resolved == "live"),
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except UploadTooLargeError as exc:
            raise HTTPException(status_code=413, detail=str(exc)) from exc
        except UploadValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except (IngestInjectionBlockedError, PromptBlockedError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return report.model_dump()

    @router.post("/ingest/batch-csv")
    async def ingest_batch_csv(
        pack_id: str = Form(...),
        file: UploadFile = File(...),
        mode: Literal["replay", "live"] | None = Form(default=None),
    ) -> dict[str, Any]:
        resolved = _resolve_mode(mode, services.settings)
        data = await file.read(5 * 1024 * 1024 + 1)
        try:
            report = await asyncio.to_thread(
                services.ingestor.ingest_batch_csv,
                pack_id=pack_id,
                filename=file.filename or "",
                data=data,
                use_live=(resolved == "live"),
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except UploadTooLargeError as exc:
            raise HTTPException(status_code=413, detail=str(exc)) from exc
        except UploadValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except (IngestInjectionBlockedError, PromptBlockedError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return report.model_dump()

    # ── Benchmarks & TCO / ROI ────────────────────────────────────────────────

    @router.get("/benchmarks/summary")
    async def get_benchmarks_summary() -> dict[str, Any]:
        return summarize_benchmarks(replay_store=services.replay_store, registry=services.registry)

    @router.post("/tco/estimate")
    async def estimate_tco(req: TCOEstimateRequest) -> dict[str, Any]:
        if req.synthesis_model not in TCO_MODEL_IDS:
            raise HTTPException(
                status_code=400,
                detail=f"Unsupported TCO model {req.synthesis_model!r}; allowed: {', '.join(TCO_MODEL_IDS)}.",
            )
        return calculate_monthly_tco_and_roi(req).model_dump()

    return router
