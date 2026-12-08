"""FastAPI HTTP & SSE routes for ACC-02 Self-Correcting Agentic Lakehouse, BI & MLOps CT."""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import asdict
from typing import Any, AsyncGenerator, Literal

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from app.core.config import DEFAULT_SYNTHESIS_MODEL, MODEL_CATALOG, Settings, validate_model_pair
from app.core.gcp_clients import GCPClientPool, run_blocking
from app.core.models import (
    AccountRiskPrediction,
    AnalysisResult,
    InvalidStateTransitionError,
    LoopStatus,
)
from app.core.pricing import estimate_monthly_tco
from app.core.security import PromptBlockedError, screen_with_model_armor
from app.core.stage_emitter import StageEmitter
from app.engines.adk_analyst_loop import ADKAnalystLoopEngine
from app.engines.bqml_explain import BQMLExplainEngine
from app.engines.drift_ct_runner import DriftCTRunner
from app.engines.notebook_exporter import build_colab_notebook
from app.engines.replay import load_recording, replay_stages_to_queue
from app.engines.safe_bq_runner import SafeBigQueryRunner
from app.engines.schema_introspector import SchemaIntrospector
from app.engines.single_shot_baseline import SingleShotSQLBaselineEngine
from app.evaluation.judge import evaluate_analysis_result
from app.evaluation.leaderboard import aggregate_benchmarks
from app.ingestion.dataset_ingestor import (
    UploadValidationError,
    parse_and_scan_upload,
    validate_metrics_yaml,
)
from app.packs.loader import PackRegistry

_SAFE_DATASET_RE = re.compile(r"^[A-Za-z0-9_]{1,128}$")


class AnalyzeStreamRequest(BaseModel):
    pack_id: str
    question_id: str = "custom"
    question: str = Field(min_length=3, max_length=1200)
    engine_id: Literal["adk_self_correcting_loop", "single_shot_sql_baseline"] = (
        "adk_self_correcting_loop"
    )
    synthesis_model: str = DEFAULT_SYNTHESIS_MODEL
    judge_model: str | None = None
    mode: Literal["replay", "live"] | None = None
    replay_speed: Literal["1x", "4x", "instant"] = "4x"
    dataset_override: str | None = None


class CompareStreamRequest(BaseModel):
    pack_id: str
    question_id: str
    question: str | None = None
    synthesis_model: str = DEFAULT_SYNTHESIS_MODEL
    judge_model: str | None = "vertex-genai-eval"
    mode: Literal["replay", "live"] | None = None
    replay_speed: Literal["1x", "4x", "instant"] = "4x"
    dataset_override: str | None = None


class NotebookExportRequest(BaseModel):
    result: AnalysisResult
    pack_title: str = "Lakehouse Analysis"


class CSMDraftRequest(BaseModel):
    account: AccountRiskPrediction
    synthesis_model: str = DEFAULT_SYNTHESIS_MODEL
    mode: Literal["replay", "live"] | None = None


class CTRetrainRequest(BaseModel):
    drift_psi: float = Field(ge=0.0, le=5.0)
    simulate_gate_failure: bool = False
    mode: Literal["replay", "live"] | None = None


class CTApproveRequest(BaseModel):
    ct_run_id: str = Field(min_length=4, max_length=80)
    challenger_sha256: str = Field(min_length=64, max_length=64)
    approved_by: str = Field(default="mlops_lead", min_length=2, max_length=80)
    mode: Literal["replay", "live"] | None = None


class CTPromoteRequest(BaseModel):
    ct_run_id: str = Field(min_length=4, max_length=80)
    challenger_sha256: str = Field(min_length=64, max_length=64)
    approval_token: str = Field(min_length=8, max_length=120)
    mode: Literal["replay", "live"] | None = None


class ValidateMetricsRequest(BaseModel):
    metrics_yaml: str = Field(min_length=5, max_length=64_000)


class TCOEstimateRequest(BaseModel):
    pack_id: str = "retail_margin_demand"
    monthly_queries: int = Field(default=1000, ge=50, le=250_000)
    synthesis_model: str = DEFAULT_SYNTHESIS_MODEL
    enable_tier2_governance: bool = True


def _sse_pack(event: str, data: Any) -> str:
    return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"


def _resolve_mode(requested: str | None, settings: Settings) -> Literal["replay", "live"]:
    eff = (requested or settings.demo_mode).strip().lower()
    if eff == "live" and not settings.live_capable:
        raise HTTPException(
            status_code=400,
            detail="Live Cloud mode requires GCP_PROJECT_ID to be configured on the server.",
        )
    return "live" if eff == "live" else "replay"


def _validate_dataset_override(ds: str | None) -> str | None:
    if not ds or not ds.strip():
        return None
    cleaned = ds.strip()
    if not _SAFE_DATASET_RE.match(cleaned):
        raise HTTPException(status_code=422, detail=f"Invalid BigQuery dataset override: {cleaned!r}")
    return cleaned


def build_router(
    *,
    settings: Settings,
    clients: GCPClientPool,
    packs: PackRegistry,
    introspector: SchemaIntrospector,
    bq_runner: SafeBigQueryRunner,
    loop_engine: ADKAnalystLoopEngine,
    baseline_engine: SingleShotSQLBaselineEngine,
    bqml_engine: BQMLExplainEngine,
    drift_runner: DriftCTRunner,
) -> APIRouter:
    router = APIRouter()

    @router.get("/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "solution_id": "acc02",
            "version": settings.app_version,
            "mode": settings.demo_mode,
            "live_capable": settings.live_capable,
            "packs_loaded": len(packs.list_packs()),
        }

    @router.get("/api/v1/meta")
    async def get_meta() -> dict[str, Any]:
        return {
            "solution_id": "acc02",
            "solution_name": "Self-Correcting Agentic Lakehouse, BI & MLOps CT",
            "version": settings.app_version,
            "default_mode": settings.demo_mode,
            "default_synthesis_model": DEFAULT_SYNTHESIS_MODEL,
            "live_capable": settings.live_capable,
            "model_armor_configured": settings.model_armor_configured,
            "max_bytes_billed": settings.max_bytes_billed,
            "bq_dataset": settings.bq_dataset,
            "engines": [
                {
                    "engine_id": "adk_self_correcting_loop",
                    "display_name": "ADK Self-Correcting LoopAgent (Recommended · Max 3 Iters)",
                    "description": "INFORMATION_SCHEMA + metrics.yaml + dry-run byte cap + anti-join-fan-out StatisticalCritic",
                },
                {
                    "engine_id": "single_shot_sql_baseline",
                    "display_name": "Single-Shot NL2SQL (Baseline)",
                    "description": "Single-pass SQL generation without semantic glossary, join rules, or critic retries",
                },
            ],
            "models": [asdict(m) for m in MODEL_CATALOG.values()],
        }

    @router.get("/api/v1/packs")
    async def list_packs() -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for p in packs.list_packs():
            out.append(
                {
                    "pack_id": p.pack_id,
                    "title": p.title,
                    "industry": p.industry,
                    "persona": p.persona,
                    "tagline": p.tagline,
                    "manual_baseline_cost_usd": p.manual_baseline_cost_usd,
                    "manual_baseline_hours": p.manual_baseline_hours,
                    "public_data_badge": p.public_data_badge,
                    "real_public_share_pct": p.real_public_share_pct,
                    "uses_biglake_parquet": p.uses_biglake_parquet,
                    "supports_mlops_ct": p.supports_mlops_ct,
                    "primary_tables": p.primary_tables,
                    "metrics_glossary": p.metrics_glossary,
                    "record_counts": p.manifest.get("record_counts", {}),
                    "questions": [asdict(q) for q in p.questions],
                }
            )
        return out

    @router.get("/api/v1/packs/{pack_id}/schema")
    async def get_pack_schema(
        pack_id: str,
        dataset_id: str | None = Query(default=None),
        mode: Literal["replay", "live"] | None = Query(default=None),
    ) -> dict[str, Any]:
        try:
            pack = packs.get_pack(pack_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        eff_mode = _resolve_mode(mode, settings)
        ds_override = _validate_dataset_override(dataset_id)
        try:
            snap = await introspector.introspect(
                pack, dataset_override=ds_override, live=(eff_mode == "live")
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Schema introspection failed: {exc}") from exc
        return snap.to_dict()

    @router.post("/api/v1/analyze/stream")
    async def analyze_stream(req: AnalyzeStreamRequest) -> StreamingResponse:
        try:
            pack = packs.get_pack(req.pack_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        try:
            validate_model_pair(req.synthesis_model, req.judge_model)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        eff_mode = _resolve_mode(req.mode, settings)
        ds_override = _validate_dataset_override(req.dataset_override)

        if eff_mode == "live" and settings.model_armor_configured:
            try:
                await run_blocking(
                    screen_with_model_armor,
                    settings=settings,
                    text=req.question,
                    mode="user_prompt",
                    raise_on_block=True,
                )
            except PromptBlockedError as exc:
                raise HTTPException(status_code=403, detail=str(exc)) from exc

        sample_q = next((q for q in pack.questions if q.question_id == req.question_id), None)

        async def _gen() -> AsyncGenerator[str, None]:
            queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
            if eff_mode == "replay":
                loaded = load_recording(
                    settings.recordings_dir,
                    engine_id=req.engine_id,
                    pack_id=req.pack_id,
                    synthesis_model=req.synthesis_model,
                    question_id=req.question_id,
                )
                if loaded is not None:
                    rec_result, rec_stages = loaded
                    await replay_stages_to_queue(rec_stages, queue, speed=req.replay_speed)
                    while not queue.empty():
                        item = queue.get_nowait()
                        yield _sse_pack(item["type"], item["data"])
                    yield _sse_pack("result", rec_result.model_dump())
                    yield _sse_pack("done", {"status": "ok"})
                    return
                fallback = AnalysisResult(
                    run_id="replay-unrecorded",
                    pack_id=req.pack_id,
                    question_id=req.question_id,
                    question=req.question,
                    engine_id=req.engine_id,
                    synthesis_model=req.synthesis_model,
                    mode="replay",
                    final_status=LoopStatus.FAILED_SAFE,
                    narrative=(
                        "No Replay recording exists for this ad-hoc question yet. "
                        "Select one of the curated pack questions for zero-credential Replay, "
                        "or switch to Live Cloud mode to run ad-hoc GoogleSQL against BigQuery."
                    ),
                )
                yield _sse_pack("result", fallback.model_dump())
                yield _sse_pack("done", {"status": "ok"})
                return

            emitter = StageEmitter(queue=queue)
            done_sentinel = object()

            async def _worker() -> AnalysisResult:
                try:
                    if req.engine_id == "adk_self_correcting_loop":
                        res = await loop_engine.run(
                            pack=pack,
                            question_id=req.question_id,
                            question=req.question,
                            synthesis_model=req.synthesis_model,
                            dataset_override=ds_override,
                            reference_notes=sample_q.reference_notes if sample_q else "",
                            preferred_chart_type=sample_q.expected_chart_type if sample_q else "bar",
                            question_title=sample_q.title if sample_q else req.question[:70],
                            emitter=emitter,
                        )
                    else:
                        res = await baseline_engine.run(
                            pack=pack,
                            question_id=req.question_id,
                            question=req.question,
                            synthesis_model=req.synthesis_model,
                            dataset_override=ds_override,
                            preferred_chart_type=sample_q.expected_chart_type if sample_q else "bar",
                            question_title=sample_q.title if sample_q else req.question[:70],
                            emitter=emitter,
                        )
                    if req.judge_model:
                        jh = await emitter.start(
                            "independent_judge",
                            f"Independent Judge ({req.judge_model})",
                            service=f"Vertex AI Eval ({req.judge_model})",
                            agent_node="independent_judge",
                        )
                        try:
                            j_scores = await evaluate_analysis_result(
                                settings=settings,
                                clients=clients,
                                result=res,
                                judge_model=req.judge_model,
                                reference_notes=sample_q.reference_notes if sample_q else "",
                            )
                            res = res.model_copy(update={"judge_scores": j_scores})
                            await emitter.complete(
                                jh,
                                detail=f"Composite {j_scores.composite_score:.0%} (Judge ${j_scores.judge_cost_usd:.4f})",
                            )
                        except Exception as j_exc:
                            await emitter.fail(jh, error=j_exc)
                    return res
                finally:
                    await queue.put({"type": "_eof", "data": done_sentinel})

            task = asyncio.create_task(_worker())
            while True:
                msg = await queue.get()
                if msg["type"] == "_eof":
                    break
                yield _sse_pack(msg["type"], msg["data"])
            try:
                final_res = await task
                yield _sse_pack("result", final_res.model_dump())
            except Exception as exc:
                yield _sse_pack("error", {"detail": str(exc)})
            yield _sse_pack("done", {"status": "ok"})

        return StreamingResponse(_gen(), media_type="text/event-stream")

    @router.post("/api/v1/compare/stream")
    async def compare_stream(req: CompareStreamRequest) -> StreamingResponse:
        try:
            pack = packs.get_pack(req.pack_id)
            sample_q = packs.get_question(req.pack_id, req.question_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        try:
            validate_model_pair(req.synthesis_model, req.judge_model)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        eff_mode = _resolve_mode(req.mode, settings)
        ds_override = _validate_dataset_override(req.dataset_override)
        question_text = (req.question or sample_q.question).strip()

        async def _gen() -> AsyncGenerator[str, None]:
            queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
            if eff_mode == "replay":
                base_loaded = load_recording(
                    settings.recordings_dir,
                    engine_id="single_shot_sql_baseline",
                    pack_id=req.pack_id,
                    synthesis_model=req.synthesis_model,
                    question_id=req.question_id,
                )
                loop_loaded = load_recording(
                    settings.recordings_dir,
                    engine_id="adk_self_correcting_loop",
                    pack_id=req.pack_id,
                    synthesis_model=req.synthesis_model,
                    question_id=req.question_id,
                )
                if base_loaded and loop_loaded:
                    b_res, b_stages = base_loaded
                    l_res, l_stages = loop_loaded
                    for s in b_stages:
                        yield _sse_pack("stage", {**s, "arm": "baseline"})
                    for s in l_stages:
                        yield _sse_pack("stage", {**s, "arm": "loop"})
                    yield _sse_pack(
                        "comparison",
                        {"baseline": b_res.model_dump(), "loop": l_res.model_dump()},
                    )
                    yield _sse_pack("done", {"status": "ok"})
                    return
                yield _sse_pack(
                    "error",
                    {"detail": "Comparison Replay recording not found for this question; switch to Live Cloud mode."},
                )
                yield _sse_pack("done", {"status": "ok"})
                return

            base_em = StageEmitter(queue=queue, arm="baseline")
            loop_em = StageEmitter(queue=queue, arm="loop")

            async def _run_arm(is_loop: bool) -> AnalysisResult:
                em = loop_em if is_loop else base_em
                if is_loop:
                    res = await loop_engine.run(
                        pack=pack,
                        question_id=sample_q.question_id,
                        question=question_text,
                        synthesis_model=req.synthesis_model,
                        dataset_override=ds_override,
                        reference_notes=sample_q.reference_notes,
                        preferred_chart_type=sample_q.expected_chart_type,
                        question_title=sample_q.title,
                        emitter=em,
                    )
                else:
                    res = await baseline_engine.run(
                        pack=pack,
                        question_id=sample_q.question_id,
                        question=question_text,
                        synthesis_model=req.synthesis_model,
                        dataset_override=ds_override,
                        preferred_chart_type=sample_q.expected_chart_type,
                        question_title=sample_q.title,
                        emitter=em,
                    )
                if req.judge_model:
                    try:
                        j = await evaluate_analysis_result(
                            settings=settings,
                            clients=clients,
                            result=res,
                            judge_model=req.judge_model,
                            reference_notes=sample_q.reference_notes,
                        )
                        res = res.model_copy(update={"judge_scores": j})
                    except Exception:
                        pass
                return res

            async def _both() -> tuple[AnalysisResult, AnalysisResult]:
                try:
                    return await asyncio.gather(_run_arm(False), _run_arm(True))
                finally:
                    await queue.put({"type": "_eof", "data": None})

            task = asyncio.create_task(_both())
            while True:
                msg = await queue.get()
                if msg["type"] == "_eof":
                    break
                yield _sse_pack(msg["type"], msg["data"])
            try:
                b_res, l_res = await task
                yield _sse_pack(
                    "comparison",
                    {"baseline": b_res.model_dump(), "loop": l_res.model_dump()},
                )
            except Exception as exc:
                yield _sse_pack("error", {"detail": str(exc)})
            yield _sse_pack("done", {"status": "ok"})

        return StreamingResponse(_gen(), media_type="text/event-stream")

    @router.post("/api/v1/notebook/export")
    async def export_notebook(req: NotebookExportRequest) -> Response:
        nb = build_colab_notebook(
            req.result,
            pack_title=req.pack_title,
            project_id_to_scrub=settings.gcp_project_id,
        )
        safe_fname = re.sub(
            r"[^a-zA-Z0-9_-]+", "_", f"acc02_{req.result.pack_id}_{req.result.question_id}"
        )
        return Response(
            content=json.dumps(nb, indent=2) + "\n",
            media_type="application/x-ipynb+json",
            headers={"Content-Disposition": f'attachment; filename="{safe_fname}.ipynb"'},
        )

    @router.get("/api/v1/mlops/accounts")
    async def get_mlops_accounts(
        limit: int = Query(default=20, ge=1, le=50),
        mode: Literal["replay", "live"] | None = Query(default=None),
    ) -> dict[str, Any]:
        eff_mode = _resolve_mode(mode, settings)
        accounts, source = await bqml_engine.list_at_risk_accounts(
            limit=limit, live=(eff_mode == "live")
        )
        total_arr_risk = round(sum(a.annual_arr_at_risk_usd for a in accounts), 2)
        return {
            "source": source,
            "model_name": "churn_champion_xgb",
            "excluded_protected_features": ["gender", "senior_citizen"],
            "count": len(accounts),
            "total_arr_at_risk_usd": total_arr_risk,
            "accounts": [a.model_dump() for a in accounts],
        }

    @router.post("/api/v1/mlops/csm-draft")
    async def draft_csm_save(req: CSMDraftRequest) -> dict[str, Any]:
        try:
            validate_model_pair(req.synthesis_model, None)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        eff_mode = _resolve_mode(req.mode, settings)
        return await bqml_engine.draft_csm_save_playbook(
            req.account,
            synthesis_model=req.synthesis_model,
            live=(eff_mode == "live"),
        )

    @router.get("/api/v1/mlops/drift")
    async def get_drift_report(
        severity: float = Query(default=0.0, ge=0.0, le=1.0),
    ) -> dict[str, Any]:
        return drift_runner.compute_drift(severity=severity).model_dump()

    @router.post("/api/v1/mlops/ct/retrain")
    async def trigger_ct_retrain(req: CTRetrainRequest) -> dict[str, Any]:
        eff_mode = _resolve_mode(req.mode, settings)
        rec = await drift_runner.trigger_ct_retrain(
            drift_psi=req.drift_psi,
            simulate_gate_failure=req.simulate_gate_failure,
            live=(eff_mode == "live"),
        )
        return rec.model_dump()

    @router.post("/api/v1/mlops/ct/approve")
    async def approve_ct_promotion(req: CTApproveRequest, request: Request) -> dict[str, Any]:
        eff_mode = _resolve_mode(req.mode, settings)
        approver = getattr(request.state, "iap_email", "") or req.approved_by
        try:
            rec = drift_runner.approve_promotion(
                ct_run_id=req.ct_run_id,
                challenger_sha256=req.challenger_sha256,
                approved_by=approver,
                live=(eff_mode == "live"),
            )
            return rec.model_dump()
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except InvalidStateTransitionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @router.post("/api/v1/mlops/ct/promote")
    async def execute_ct_promotion(req: CTPromoteRequest) -> dict[str, Any]:
        eff_mode = _resolve_mode(req.mode, settings)
        try:
            rec = drift_runner.execute_promotion(
                ct_run_id=req.ct_run_id,
                challenger_sha256=req.challenger_sha256,
                approval_token=req.approval_token,
                live=(eff_mode == "live"),
            )
            return rec.model_dump()
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except InvalidStateTransitionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @router.get("/api/v1/mlops/ct/runs")
    async def list_ct_runs() -> list[dict[str, Any]]:
        return [r.model_dump() for r in drift_runner.list_runs()]

    @router.post("/api/v1/ingest/upload")
    async def upload_byo_dataset(
        file: UploadFile = File(...),
        load_to_bigquery: bool = Form(default=False),
        target_table_name: str = Form(default=""),
        mode: Literal["replay", "live"] = Form(default="replay"),
    ) -> dict[str, Any]:
        eff_mode = _resolve_mode(mode, settings)
        content = await file.read()
        try:
            return await run_blocking(
                parse_and_scan_upload,
                filename=file.filename or "",
                content=content,
                settings=settings,
                clients=clients,
                load_to_bigquery=(load_to_bigquery and eff_mode == "live"),
                target_table_name=target_table_name or None,
                use_cloud_dlp=(eff_mode == "live"),
            )
        except UploadValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/api/v1/ingest/validate-metrics")
    async def validate_customer_metrics(req: ValidateMetricsRequest) -> dict[str, Any]:
        try:
            return validate_metrics_yaml(req.metrics_yaml)
        except UploadValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/api/v1/benchmarks/summary")
    async def benchmarks_summary() -> dict[str, Any]:
        return aggregate_benchmarks(settings.recordings_dir)

    @router.post("/api/v1/tco/estimate")
    async def tco_estimate(req: TCOEstimateRequest) -> dict[str, Any]:
        try:
            res = estimate_monthly_tco(
                pack_id=req.pack_id,
                monthly_queries=req.monthly_queries,
                synthesis_model=req.synthesis_model,
                enable_tier2_governance=req.enable_tier2_governance,
            )
            return {k: v.model_dump() for k, v in res.items()}
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/api/v1/releases")
    async def get_releases() -> JSONResponse:
        if not settings.releases_path.exists():
            return JSONResponse({"solution_id": "acc02", "releases": []})
        return JSONResponse(json.loads(settings.releases_path.read_text(encoding="utf-8")))

    return router
