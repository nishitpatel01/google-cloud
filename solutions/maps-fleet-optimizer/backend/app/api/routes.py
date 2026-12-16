"""FastAPI HTTP & SSE Runtime for STR-07 Grounded Fleet, Home-Health & Field-Visit Optimizer."""

from __future__ import annotations

import asyncio
import json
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
    DispatchOptimizationResult,
    DispatchRunSummary,
    StageEvent,
    TCOEstimateRequest,
    VehicleRoutePlan,
    VisitStop,
)
from app.core.pricing import calculate_monthly_tco_and_roi
from app.core.security import PromptBlockedError, screen_with_model_armor
from app.core.stage_emitter import StageEmitter
from app.engines.adk_fleet_optimizer import ADKFleetOptimizer
from app.engines.dispatch_broker import DispatchPublishBroker
from app.engines.maps_client import MapsGroundingClient
from app.engines.policy_retriever import PolicyRetriever
from app.engines.replay import ReplayStore
from app.engines.single_shot_planner import SingleShotRoutePlanner
from app.evaluation.judge import evaluate_dispatch_result
from app.evaluation.leaderboard import summarize_benchmarks
from app.ingestion.fleet_ingestor import (
    BYOFleetIngestor,
    IngestInjectionBlockedError,
    UploadTooLargeError,
    UploadValidationError,
)
from app.packs.loader import PackRegistry


@dataclass
class AppServices:
    settings: Settings
    registry: PackRegistry
    clients: GCPClientPool
    maps_client: MapsGroundingClient
    retriever: PolicyRetriever
    adk_engine: ADKFleetOptimizer
    baseline_engine: SingleShotRoutePlanner
    broker: DispatchPublishBroker
    replay_store: ReplayStore
    ingestor: BYOFleetIngestor
    recent_runs: list[dict[str, Any]] = field(default_factory=list)


# ── Request Models ────────────────────────────────────────────────────────────


class OptimizeRequest(BaseModel):
    pack_id: str = Field(..., min_length=2, max_length=80)
    scenario_id: str = Field(..., min_length=2, max_length=80)
    engine_id: Literal["adk_maps_fleet_optimizer", "single_shot_route_planner"] = "adk_maps_fleet_optimizer"
    synthesis_model: str = DEFAULT_SYNTHESIS_MODEL
    mode: Literal["replay", "live"] | None = None
    dispatcher_prompt: str | None = Field(default=None, max_length=2000)
    dispatch_note: str | None = Field(default=None, max_length=2000)
    traffic_multiplier: float | None = Field(default=None, ge=0.8, le=3.0)
    extra_stop: VisitStop | None = None
    persist_bq: bool = False


class CompareRequest(BaseModel):
    pack_id: str = Field(..., min_length=2, max_length=80)
    scenario_id: str = Field(..., min_length=2, max_length=80)
    synthesis_model: str = DEFAULT_SYNTHESIS_MODEL
    judge_model: str = "vertex-genai-eval"
    mode: Literal["replay", "live"] | None = None


class EvaluateRequest(BaseModel):
    result: DispatchOptimizationResult
    judge_model: str = "vertex-genai-eval"
    mode: Literal["replay", "live"] | None = None


class DispatchDraftRequest(BaseModel):
    run_id: str = Field(..., min_length=2, max_length=80)
    pack_id: str = Field(..., min_length=2, max_length=80)
    scenario_id: str = Field(..., min_length=2, max_length=80)
    dispatcher_id: str = Field(default="DISP-OPS-01", min_length=2, max_length=120)
    routes: list[VehicleRoutePlan] = Field(default_factory=list)
    violation_count: int = Field(default=0, ge=0, le=500)
    dispatcher_notes: str = Field(default="", max_length=4000)


class DispatchApproveRequest(BaseModel):
    approver_id: str = Field(..., min_length=2, max_length=120)
    payload_sha256: str = Field(..., min_length=16, max_length=128)
    approval_token: str = Field(..., min_length=8, max_length=128)


class DispatchPublishRequest(BaseModel):
    payload_sha256: str = Field(..., min_length=16, max_length=128)
    approval_token: str = Field(..., min_length=8, max_length=128)
    webhook_url: str = Field(default="", max_length=512)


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


def _maybe_record_run(services: AppServices, result: DispatchOptimizationResult) -> None:
    if result.engine_id != "adk_maps_fleet_optimizer":
        return
    summary = DispatchRunSummary(
        run_id=result.run_id,
        pack_id=result.pack_id,
        scenario_id=result.scenario_id,
        engine_id=result.engine_id,
        decision_state=result.decision_state,
        total_miles=result.comparison.optimized_total_miles,
        miles_saved=result.comparison.miles_saved,
        violation_count=result.verdict.violation_count,
        citation_precision=result.verdict.citation_precision,
        summary=result.executive_summary[:320],
    )
    services.broker.record_run(summary)
    services.recent_runs.insert(0, summary.model_dump())
    del services.recent_runs[50:]


async def _execute_optimization(
    services: AppServices,
    req: OptimizeRequest,
    *,
    resolved_mode: Literal["replay", "live"],
    emitter: StageEmitter | None = None,
    record_run: bool = True,
) -> tuple[DispatchOptimizationResult, list[StageEvent]]:
    try:
        validate_model_pair(req.synthesis_model, None)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        services.registry.get_scenario(req.pack_id, req.scenario_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    em = emitter or StageEmitter(arm="adk" if req.engine_id == "adk_maps_fleet_optimizer" else "baseline")

    has_custom_override = any(
        x is not None
        for x in (req.dispatcher_prompt, req.dispatch_note, req.traffic_multiplier, req.extra_stop)
    )

    if resolved_mode == "replay" and not has_custom_override:
        result, stages = services.replay_store.load_recording(
            pack_id=req.pack_id,
            scenario_id=req.scenario_id,
            engine_id=req.engine_id,
        )
        for st in stages:
            await em.emit(st.stage_id, st.label, st.detail, status=st.status, duration_ms=st.duration_ms, arm=st.arm)
        if record_run:
            _maybe_record_run(services, result)
        return result, stages

    if resolved_mode == "live" and services.settings.model_armor_configured and req.engine_id == "adk_maps_fleet_optimizer":
        combined = f"{req.dispatcher_prompt or ''} {req.dispatch_note or ''}".strip()
        if combined:
            try:
                await asyncio.to_thread(
                    screen_with_model_armor,
                    settings=services.settings,
                    text=combined,
                    mode="user_prompt",
                    raise_on_block=True,
                )
            except PromptBlockedError as exc:
                raise HTTPException(status_code=403, detail=str(exc)) from exc
            except Exception:
                pass

    if req.engine_id == "single_shot_route_planner":
        if resolved_mode == "replay":
            result, stages = services.replay_store.load_recording(
                pack_id=req.pack_id,
                scenario_id=req.scenario_id,
                engine_id=req.engine_id,
            )
            for st in stages:
                await em.emit(st.stage_id, st.label, st.detail, status=st.status, duration_ms=st.duration_ms)
            return result, stages
        result = await services.baseline_engine.optimize(
            pack_id=req.pack_id,
            scenario_id=req.scenario_id,
            synthesis_model=req.synthesis_model,
            dispatcher_prompt=req.dispatcher_prompt,
            dispatch_note=req.dispatch_note,
            emitter=em,
        )
        return result, list(em.events)

    # ADK Fleet Optimizer (live OR custom offline replay with overridden surge/extra stop/note)
    result = await services.adk_engine.optimize(
        pack_id=req.pack_id,
        scenario_id=req.scenario_id,
        synthesis_model=req.synthesis_model,
        dispatcher_prompt=req.dispatcher_prompt,
        dispatch_note=req.dispatch_note,
        traffic_multiplier=req.traffic_multiplier,
        extra_stop=req.extra_stop,
        use_live=(resolved_mode == "live"),
        persist_bq=(req.persist_bq and resolved_mode == "live"),
        emitter=em,
    )
    if record_run:
        _maybe_record_run(services, result)
    return result, list(em.events)


# ── Router Factory ────────────────────────────────────────────────────────────


def build_api_router(services: AppServices) -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["maps-fleet-optimizer"])

    @router.get("/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "solution_id": "str07",
            "version": services.settings.app_version,
            "demo_mode": services.settings.demo_mode,
            "packs_loaded": len(services.registry.list_packs()),
            "fixtures_loaded": len(services.replay_store.list_fixtures()),
        }

    @router.get("/config")
    async def get_config() -> dict[str, Any]:
        return {
            "solution_id": "str07",
            "version": services.settings.app_version,
            "demo_mode": services.settings.demo_mode,
            "live_capable": services.settings.live_capable,
            "model_armor_configured": services.settings.model_armor_configured,
            "enforce_zero_constraint_violation": True,
            "default_synthesis_model": DEFAULT_SYNTHESIS_MODEL,
            "default_judge_model": "vertex-genai-eval",
            "default_eval_autorater": DEFAULT_EVAL_AUTORATER_MODEL,
            "default_embedding_model": DEFAULT_EMBEDDING_MODEL,
            "max_matrix_elements": services.settings.max_matrix_elements,
            "max_two_opt_iterations": services.settings.max_two_opt_iterations,
            "tco_model_ids": list(TCO_MODEL_IDS),
            "models": [
                {
                    "model_id": spec.model_id,
                    "display_name": spec.display_name,
                    "provider": spec.provider,
                    "location": spec.location,
                    "input_cost_per_1m_usd": spec.input_cost_per_1m_usd,
                    "output_cost_per_1m_usd": spec.output_cost_per_1m_usd,
                    "supports_synthesis": spec.supports_synthesis,
                    "supports_judge": spec.supports_judge,
                    "supports_maps_grounding": spec.supports_maps_grounding,
                    "notes": spec.notes,
                }
                for spec in MODEL_CATALOG.values()
            ],
        }

    @router.get("/releases")
    async def get_releases() -> dict[str, Any]:
        rel_path = services.settings.data_dir / "releases.json"
        if not rel_path.is_file():
            return {"solution_id": "str07", "releases": []}
        return json.loads(rel_path.read_text(encoding="utf-8"))

    @router.get("/packs")
    async def list_packs() -> dict[str, Any]:
        packs = services.registry.list_packs()
        return {
            "packs": [
                {
                    "pack_id": p.pack_id,
                    "title": p.title,
                    "industry": p.industry,
                    "metro_area": p.metro_area,
                    "center_lat": p.center_lat,
                    "center_lng": p.center_lng,
                    "summary": p.summary,
                    "allow_constraint_violation": p.allow_constraint_violation,
                    "avg_urban_mph": p.avg_urban_mph,
                    "vehicle_count": len(p.vehicles),
                    "stop_count": len(p.stops),
                    "scenario_count": len(p.scenarios),
                    "policy_count": len(p.policy_chunks),
                    "place_count": len(p.places),
                    "regulatory_sources": p.regulatory_sources,
                    "scenarios": [
                        {
                            "scenario_id": sc.scenario_id,
                            "title": sc.title,
                            "priority": sc.priority,
                            "expected_state": sc.expected_state.value,
                            "traffic_multiplier": sc.traffic_multiplier,
                            "has_urgent_stop": sc.urgent_stop is not None,
                        }
                        for sc in p.scenarios
                    ],
                }
                for p in packs
            ]
        }

    @router.get("/packs/{pack_id}")
    async def get_pack(pack_id: str) -> dict[str, Any]:
        try:
            pack = services.registry.get_pack(pack_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return pack.model_dump()

    @router.get("/packs/{pack_id}/scenarios/{scenario_id}")
    async def get_scenario(pack_id: str, scenario_id: str) -> dict[str, Any]:
        try:
            pack, sc, vehicles, stops = services.registry.resolve_scenario_inputs(pack_id, scenario_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {
            "pack_id": pack.pack_id,
            "metro_area": pack.metro_area,
            "scenario": sc.model_dump(),
            "vehicles": [v.model_dump() for v in vehicles],
            "stops": [s.model_dump() for s in stops],
        }

    @router.get("/policies/search")
    async def search_policies(
        pack_id: str = Query(..., min_length=2, max_length=80),
        q: str = Query(..., min_length=2, max_length=500),
        top_k: int = Query(default=4, ge=1, le=20),
        mode: Literal["replay", "live"] | None = Query(default=None),
    ) -> dict[str, Any]:
        try:
            services.registry.get_pack(pack_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        resolved = _resolve_mode(mode, services.settings)
        chunks, source = await asyncio.to_thread(
            services.retriever.search_policies,
            pack_id=pack_id,
            query=q,
            top_k=top_k,
            use_live_bq=(resolved == "live"),
        )
        return {"pack_id": pack_id, "query": q, "source": source, "results": [c.model_dump() for c in chunks]}

    @router.get("/places/search")
    async def search_places(
        q: str = Query(..., min_length=2, max_length=200),
        pack_id: str | None = Query(default=None),
        page_size: int = Query(default=3, ge=1, le=10),
        mode: Literal["replay", "live"] | None = Query(default=None),
    ) -> dict[str, Any]:
        resolved = _resolve_mode(mode, services.settings)
        if resolved == "live":
            hits = await asyncio.to_thread(services.maps_client.search_places_text, query=q, page_size=page_size)
            if hits:
                return {"query": q, "source": "places_api_new", "results": [h.model_dump() for h in hits]}
        # Deterministic offline match against pack grounded places
        packs = [services.registry.get_pack(pack_id)] if pack_id else services.registry.list_packs()
        q_low = q.strip().lower()
        matches = []
        for p in packs:
            for pl in p.places:
                if q_low in pl.name.lower() or q_low in pl.address.lower() or q_low in p.metro_area.lower():
                    matches.append(
                        {
                            "title": pl.name,
                            "uri": pl.google_maps_uri,
                            "place_id": pl.place_id,
                            "source": pl.provenance,
                            "lat": pl.lat,
                            "lng": pl.lng,
                            "address": pl.address,
                        }
                    )
        return {"query": q, "source": "cached_pack_places", "results": matches[:page_size]}

    @router.post("/optimize")
    async def optimize(req: OptimizeRequest) -> dict[str, Any]:
        resolved = _resolve_mode(req.mode, services.settings)
        result, stages = await _execute_optimization(services, req, resolved_mode=resolved, record_run=True)
        return {"result": result.model_dump(), "stages": [s.model_dump() for s in stages]}

    @router.post("/optimize/stream")
    async def optimize_stream(req: OptimizeRequest) -> StreamingResponse:
        resolved = _resolve_mode(req.mode, services.settings)
        queue: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()

        async def _on_stage(ev: StageEvent) -> None:
            await queue.put(("stage", ev.model_dump()))

        async def _worker() -> None:
            try:
                em = StageEmitter(callback=_on_stage, arm="adk" if req.engine_id == "adk_maps_fleet_optimizer" else "baseline")
                result, _ = await _execute_optimization(
                    services,
                    req,
                    resolved_mode=resolved,
                    emitter=em,
                    record_run=True,
                )
                await queue.put(("result", result.model_dump()))
                await queue.put(("done", {"run_id": result.run_id, "decision_state": result.decision_state.value}))
            except HTTPException as exc:
                await queue.put(("error", {"status_code": exc.status_code, "detail": str(exc.detail)}))
            except Exception as exc:
                await queue.put(("error", {"status_code": 500, "detail": f"Optimization failed: {type(exc).__name__}"}))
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

        return StreamingResponse(_gen(), media_type="text/event-stream")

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
                adk_req = OptimizeRequest(
                    pack_id=req.pack_id,
                    scenario_id=req.scenario_id,
                    engine_id="adk_maps_fleet_optimizer",
                    synthesis_model=req.synthesis_model,
                    mode=resolved,
                    persist_bq=False,
                )
                base_req = OptimizeRequest(
                    pack_id=req.pack_id,
                    scenario_id=req.scenario_id,
                    engine_id="single_shot_route_planner",
                    synthesis_model=req.synthesis_model,
                    mode=resolved,
                    persist_bq=False,
                )
                # record_run=False prevents head-to-head comparisons from inflating the dispatch ledger.
                (adk_res, _), (base_res, _) = await asyncio.gather(
                    _execute_optimization(
                        services, adk_req, resolved_mode=resolved, emitter=StageEmitter(_on_stage, arm="adk"), record_run=False
                    ),
                    _execute_optimization(
                        services, base_req, resolved_mode=resolved, emitter=StageEmitter(_on_stage, arm="baseline"), record_run=False
                    ),
                )
                await queue.put(("adk_result", adk_res.model_dump()))
                await queue.put(("baseline_result", base_res.model_dump()))

                allow_live_eval = resolved == "live"
                adk_scores, base_scores = await asyncio.gather(
                    evaluate_dispatch_result(
                        settings=services.settings,
                        clients=services.clients,
                        result=adk_res,
                        expected_state=scenario.expected_state.value,
                        expected_violation_codes=scenario.expected_violation_codes,
                        judge_model=req.judge_model,
                        allow_live=allow_live_eval,
                    ),
                    evaluate_dispatch_result(
                        settings=services.settings,
                        clients=services.clients,
                        result=base_res,
                        expected_state=scenario.expected_state.value,
                        expected_violation_codes=scenario.expected_violation_codes,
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
                            "expected_state": scenario.expected_state.value,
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
                            "adk_maps_cost_usd": adk_res.maps_cost_usd,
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

        return StreamingResponse(_gen(), media_type="text/event-stream")

    @router.post("/evaluate/result")
    async def evaluate_result(req: EvaluateRequest) -> dict[str, Any]:
        try:
            validate_model_pair(req.result.synthesis_model, req.judge_model)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        resolved = _resolve_mode(req.mode, services.settings)
        try:
            sc = services.registry.get_scenario(req.result.pack_id, req.result.scenario_id)
            exp_state = sc.expected_state.value
            exp_codes = sc.expected_violation_codes
        except KeyError:
            exp_state = req.result.decision_state.value
            exp_codes = []
        scores = await evaluate_dispatch_result(
            settings=services.settings,
            clients=services.clients,
            result=req.result,
            expected_state=exp_state,
            expected_violation_codes=exp_codes,
            judge_model=req.judge_model,
            allow_live=(resolved == "live"),
        )
        return {"scores": scores.model_dump()}

    # ── Two-Click SHA-256 Dispatch Publish & Ledger ───────────────────────────

    @router.get("/dispatch/runs")
    async def list_dispatch_runs(pack_id: str | None = Query(default=None)) -> dict[str, Any]:
        return {"runs": [r.model_dump() for r in services.broker.list_runs(pack_id=pack_id)]}

    @router.get("/dispatch/records")
    async def list_dispatch_records(pack_id: str | None = Query(default=None)) -> dict[str, Any]:
        return {"records": [r.model_dump() for r in services.broker.list_records(pack_id=pack_id)]}

    @router.post("/dispatch/draft")
    async def draft_dispatch(req: DispatchDraftRequest) -> dict[str, Any]:
        try:
            rec = services.broker.create_draft(
                run_id=req.run_id,
                pack_id=req.pack_id,
                scenario_id=req.scenario_id,
                dispatcher_id=req.dispatcher_id,
                routes=req.routes,
                violation_count=req.violation_count,
                dispatcher_notes=req.dispatcher_notes,
            )
            return {"record": rec.model_dump()}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/dispatch/{publish_id}/approve")
    async def approve_dispatch(publish_id: str, req: DispatchApproveRequest) -> dict[str, Any]:
        try:
            rec = services.broker.approve_draft(
                publish_id=publish_id,
                approver_id=req.approver_id,
                payload_sha256=req.payload_sha256,
                approval_token=req.approval_token,
            )
            return {"record": rec.model_dump()}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @router.post("/dispatch/{publish_id}/publish")
    async def publish_dispatch(publish_id: str, req: DispatchPublishRequest) -> dict[str, Any]:
        try:
            rec = services.broker.publish_draft(
                publish_id=publish_id,
                payload_sha256=req.payload_sha256,
                approval_token=req.approval_token,
                webhook_url=req.webhook_url,
            )
            return {"record": rec.model_dump()}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            msg = str(exc)
            code = 400 if ("webhook" in msg.lower() or "ssrf" in msg.lower()) else 409
            raise HTTPException(status_code=code, detail=msg) from exc

    @router.get("/dispatch/{publish_id}/manifest.pdf")
    async def download_manifest_pdf(publish_id: str) -> Response:
        try:
            pdf_bytes = services.broker.render_manifest_pdf(publish_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        safe_id = "".join(ch for ch in publish_id if ch.isalnum() or ch in ("-", "_"))[:40] or "manifest"
        return Response(
            content=pdf_bytes,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="dispatch-manifest-{safe_id}.pdf"',
                "X-Content-Type-Options": "nosniff",
            },
        )

    # ── BYO Fleet CSV, Dispatch Rules YAML & Policy Ingestion ─────────────────

    @router.post("/ingest/technicians")
    async def ingest_technicians(
        pack_id: str = Form(...),
        file: UploadFile = File(...),
        mode: Literal["replay", "live"] | None = Form(default=None),
    ) -> dict[str, Any]:
        resolved = _resolve_mode(mode, services.settings)
        data = await file.read()
        try:
            report = await asyncio.to_thread(
                services.ingestor.ingest_technicians_csv,
                pack_id=pack_id,
                filename=file.filename or "",
                data=data,
                use_live_gcp=(resolved == "live"),
            )
            return {"report": report.model_dump()}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except UploadTooLargeError as exc:
            raise HTTPException(status_code=413, detail=str(exc)) from exc
        except IngestInjectionBlockedError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except UploadValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/ingest/stops")
    async def ingest_stops(
        pack_id: str = Form(...),
        file: UploadFile = File(...),
        mode: Literal["replay", "live"] | None = Form(default=None),
    ) -> dict[str, Any]:
        resolved = _resolve_mode(mode, services.settings)
        data = await file.read()
        try:
            report = await asyncio.to_thread(
                services.ingestor.ingest_stops_csv,
                pack_id=pack_id,
                filename=file.filename or "",
                data=data,
                use_live_gcp=(resolved == "live"),
            )
            return {"report": report.model_dump()}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except UploadTooLargeError as exc:
            raise HTTPException(status_code=413, detail=str(exc)) from exc
        except IngestInjectionBlockedError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except UploadValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/ingest/dispatch-rules")
    async def ingest_dispatch_rules(
        pack_id: str = Form(...),
        file: UploadFile = File(...),
        mode: Literal["replay", "live"] | None = Form(default=None),
    ) -> dict[str, Any]:
        resolved = _resolve_mode(mode, services.settings)
        data = await file.read()
        try:
            report = await asyncio.to_thread(
                services.ingestor.ingest_dispatch_rules_yaml,
                pack_id=pack_id,
                filename=file.filename or "",
                data=data,
                use_live_gcp=(resolved == "live"),
            )
            return {"report": report.model_dump()}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except UploadTooLargeError as exc:
            raise HTTPException(status_code=413, detail=str(exc)) from exc
        except IngestInjectionBlockedError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except UploadValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/ingest/policy")
    async def ingest_policy(
        pack_id: str = Form(...),
        file: UploadFile = File(...),
        citation_prefix: str = Form(default=""),
        mode: Literal["replay", "live"] | None = Form(default=None),
    ) -> dict[str, Any]:
        resolved = _resolve_mode(mode, services.settings)
        data = await file.read()
        try:
            report = await asyncio.to_thread(
                services.ingestor.ingest_policy_doc,
                pack_id=pack_id,
                filename=file.filename or "",
                data=data,
                citation_prefix=citation_prefix,
                use_live_gcp=(resolved == "live"),
            )
            return {"report": report.model_dump()}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except UploadTooLargeError as exc:
            raise HTTPException(status_code=413, detail=str(exc)) from exc
        except IngestInjectionBlockedError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except UploadValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # ── Benchmarks & Fleet ROI / 5-Model TCO ──────────────────────────────────

    @router.get("/benchmarks/summary")
    async def benchmarks_summary() -> dict[str, Any]:
        return summarize_benchmarks(replay_store=services.replay_store, registry=services.registry)

    @router.post("/tco/estimate")
    async def tco_estimate(req: TCOEstimateRequest) -> dict[str, Any]:
        primary = calculate_monthly_tco_and_roi(req)
        matrix = [
            calculate_monthly_tco_and_roi(req.model_copy(update={"synthesis_model": mid})).model_dump()
            for mid in TCO_MODEL_IDS
        ]
        return {"estimate": primary.model_dump(), "matrix": matrix}

    return router
