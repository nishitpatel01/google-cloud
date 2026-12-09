"""FastAPI HTTP & SSE endpoints for ACC-03 Omnichannel Support, Live Rep Assist & SOP Coach."""

from __future__ import annotations

import asyncio
import base64
import json
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, AsyncGenerator, Literal

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.core.citation_policy_critic import (
    decide_routing_state,
    detect_prompt_injection,
    detect_restricted_action,
    estimate_frustration_score,
    verify_response_citations_and_policy,
)
from app.core.config import (
    DEFAULT_SYNTHESIS_MODEL,
    MODEL_CATALOG,
    TCO_MODEL_IDS,
    Settings,
    validate_model_pair,
)
from app.core.dlp_guard import scrub_text_with_dlp
from app.core.gcp_clients import GCPClientPool, run_blocking
from app.core.models import (
    IllegalStateTransitionError,
    RepAssistBrief,
    SupportResult,
    SupportRoutingState,
    VisionDiagnostic,
    compute_payload_sha256,
)
from app.core.pricing import estimate_monthly_tco
from app.core.security import PromptBlockedError, screen_with_model_armor
from app.core.ssrf_guard import SSRFViolationError
from app.core.stage_emitter import StageEmitter
from app.engines.adaptive_coach_agent import AdaptiveCoachEngine
from app.engines.adk_support_engine import ADKOmnichannelSupportEngine
from app.engines.handoff_broker import HandoffBroker
from app.engines.kb_retriever import HybridKBRetriever
from app.engines.replay import load_recording, replay_stages_to_queue
from app.engines.single_shot_bot import SingleShotSupportBaselineEngine
from app.engines.vision_triage import VisionTriageEngine
from app.evaluation.judge import evaluate_support_deterministic, evaluate_support_result
from app.evaluation.leaderboard import summarize_benchmarks
from app.ingestion.dataset_ingestor import (
    BYOKBIngestor,
    UploadTooLargeError,
    UploadValidationError,
)
from app.packs.loader import PackDefinition, PackRegistry

MAX_IMAGE_BYTES = 5 * 1024 * 1024  # 5 MiB
ALLOWED_IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp"})


@dataclass
class AppServices:
    settings: Settings
    registry: PackRegistry
    clients: GCPClientPool
    retriever: HybridKBRetriever
    vision: VisionTriageEngine
    broker: HandoffBroker
    adk_engine: ADKOmnichannelSupportEngine
    baseline_engine: SingleShotSupportBaselineEngine
    coach_engine: AdaptiveCoachEngine
    ingestor: BYOKBIngestor
    live_results: list[SupportResult] = field(default_factory=list)


# --- Request Contracts --------------------------------------------------------


class SupportRequest(BaseModel):
    pack_id: str
    ticket_id: str = ""
    customer_message: str = ""
    synthesis_model: str = DEFAULT_SYNTHESIS_MODEL
    mode: Literal["replay", "live"] | None = None
    speed: Literal["1x", "4x", "instant"] = "4x"
    image_asset: str = ""
    image_base64: str = ""
    image_filename: str = ""
    image_mime: str = "image/png"


class HandoffReviewRequest(BaseModel):
    rep_reply_text: str = Field(min_length=1, max_length=4000)
    crm_wrapup_note: str = Field(min_length=1, max_length=4000)
    crm_category: str | None = None
    crm_priority: Literal["P1", "P2", "P3"] | None = None
    live: bool | None = None


class HandoffApproveRequest(BaseModel):
    payload_sha256: str = Field(min_length=16, max_length=128)
    approved_by: str = "support_rep_lead"
    live: bool | None = None


class HandoffExecuteRequest(BaseModel):
    payload_sha256: str = Field(min_length=16, max_length=128)
    approval_token: str = Field(min_length=8, max_length=128)
    webhook_url: str | None = None
    live: bool | None = None


class CoachEvaluateRequest(BaseModel):
    pack_id: str
    scenario_id: str
    learner_id: str = "rep-jordan"
    learner_answer: str = Field(min_length=1, max_length=4000)
    synthesis_model: str = DEFAULT_SYNTHESIS_MODEL
    mode: Literal["replay", "live"] | None = None


class CompareRequest(BaseModel):
    pack_id: str
    ticket_id: str = ""
    customer_message: str = ""
    synthesis_model: str = DEFAULT_SYNTHESIS_MODEL
    judge_model: str | None = "vertex-genai-eval"
    mode: Literal["replay", "live"] | None = None
    speed: Literal["1x", "4x", "instant"] = "4x"
    image_asset: str = ""


class TCOEstimateRequest(BaseModel):
    monthly_sessions: int = Field(default=10_000, ge=100, le=500_000)
    synthesis_model: str = DEFAULT_SYNTHESIS_MODEL
    manual_ticket_cost_usd: float = Field(default=16.0, ge=1.0, le=500.0)
    deflection_rate: float = Field(default=0.45, ge=0.05, le=0.85)
    aht_reduction_rate: float = Field(default=0.35, ge=0.05, le=0.75)
    vision_share: float = Field(default=0.20, ge=0.0, le=1.0)
    enable_tier2_ccai: bool = True


# --- Helpers ------------------------------------------------------------------


def _sse_format(event: str, data: Any) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _effective_mode(req_mode: str | None, settings: Settings) -> Literal["replay", "live"]:
    chosen = (req_mode or settings.demo_mode).strip().lower()
    if chosen == "live" and settings.live_capable:
        return "live"
    return "replay"


def _resolve_pack(services: AppServices, pack_id: str) -> PackDefinition:
    try:
        return services.registry.get_pack(pack_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


def _resolve_image_payload(
    services: AppServices,
    *,
    pack_id: str,
    image_asset: str,
    image_base64: str,
    image_filename: str,
    image_mime: str,
) -> tuple[bytes | None, str, str]:
    if image_base64.strip():
        raw_b64 = image_base64.strip()
        if "," in raw_b64 and raw_b64.lower().startswith("data:"):
            header, raw_b64 = raw_b64.split(",", 1)
            if "image/jpeg" in header:
                image_mime = "image/jpeg"
            elif "image/webp" in header:
                image_mime = "image/webp"
        try:
            img_bytes = base64.b64decode(raw_b64, validate=True)
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Invalid base64 diagnostic image payload.") from exc
        if len(img_bytes) > MAX_IMAGE_BYTES:
            raise HTTPException(status_code=413, detail="Diagnostic image exceeds 5 MiB limit.")
        fname = Path(image_filename or "upload.png").name
        ext = Path(fname).suffix.lower() or ".png"
        if ext not in ALLOWED_IMAGE_EXTS:
            raise HTTPException(status_code=400, detail=f"Unsupported diagnostic image type: {ext}")
        return img_bytes, image_mime or "image/png", fname

    if image_asset.strip():
        try:
            p = services.registry.resolve_asset_path(pack_id, image_asset.strip())
        except (ValueError, FileNotFoundError) as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return p.read_bytes(), "image/png", p.name

    return None, "image/png", ""


async def _run_deterministic_offline_support(
    services: AppServices,
    *,
    pack: PackDefinition,
    ticket_id: str,
    customer_message: str,
    synthesis_model: str,
    expected_routing: str,
    image_filename: str,
    emitter: StageEmitter,
    engine_id: Literal["adk_omnichannel_assist", "single_shot_support_bot"] = "adk_omnichannel_assist",
) -> SupportResult:
    """Zero-credential deterministic offline execution for custom prompts or unrecorded tickets."""
    run_id = f"{'sup' if engine_id == 'adk_omnichannel_assist' else 'base'}-{uuid.uuid4().hex[:8]}"
    byo_chunks = services.ingestor.list_chunks(pack_id=pack.pack_id)

    if engine_id == "single_shot_support_bot":
        h = await emitter.start(
            "baseline_lexical_lookup",
            "Single-Shot Naive Keyword Lookup (Offline Replay)",
            service="Local Keyword Search",
            agent_node="baseline_kb",
        )
        chunks, _ = await services.retriever.retrieve(
            pack=pack, query=customer_message, top_k=3, live=False
        )
        await emitter.complete(h, chunk_count=len(chunks), detail=f"Top-3 snippets: {[c.chunk_id for c in chunks]}")
        reply = (
            f"Try restarting the affected component and reviewing {chunks[0].doc_title}. "
            "No escalation needed."
            if chunks
            else "Please retry your operation."
        )
        critic = verify_response_citations_and_policy(
            customer_message=customer_message,
            reply_text=reply,
            retrieved_chunk_ids=[c.chunk_id for c in chunks],
            require_citations=True,
        )
        return SupportResult(
            run_id=run_id,
            pack_id=pack.pack_id,
            ticket_id=ticket_id or "custom",
            customer_message=customer_message,
            scrubbed_message=customer_message,
            engine_id="single_shot_support_bot",
            synthesis_model=synthesis_model,
            mode="replay",
            routing_state=SupportRoutingState.DEFLECTED_SELF_SERVICE,
            expected_routing=expected_routing,
            confidence_score=0.64,
            frustration_score=estimate_frustration_score(customer_message),
            customer_reply=reply,
            resolution_steps=[],
            retrieved_chunks=chunks,
            critic_verdict=critic,
            total_latency_ms=42,
            engine_cost_usd=0.0,
        )

    h1 = await emitter.start(
        "intake_dlp_guard",
        "IntakeGuardAgent: Offline DLP Redaction & Prompt-Injection Shield",
        service="DLP Guard + Policy Critic",
        agent_node="intake_guard",
    )
    dlp = scrub_text_with_dlp(customer_message, use_cloud_dlp=False)
    inj, inj_reasons = detect_prompt_injection(dlp.scrubbed_text)
    restricted = detect_restricted_action(dlp.scrubbed_text)
    frust = estimate_frustration_score(dlp.scrubbed_text)
    await emitter.complete(
        h1,
        status="warning" if (inj or restricted or frust >= 0.70) else "completed",
        detail=f"DLP scrubbed {dlp.findings_count} PII item(s); frustration={frust:.2f}",
    )

    vdiag: VisionDiagnostic | None = None
    if image_filename and not inj:
        h_v = await emitter.start(
            "vision_triage",
            f"MultimodalVisionTriageAgent: Inspecting {image_filename} (Offline Replay)",
            service=f"Vision Metadata ({synthesis_model})",
            agent_node="vision_triage",
        )
        vdiag = VisionDiagnostic(
            image_filename=image_filename,
            detected_artifact=f"Diagnostic Attachment ({image_filename})",
            error_codes=[Path(image_filename).stem.upper()],
            led_or_status_pattern="Offline Replay metadata preview (switch to Live mode for Gemini 4 Vision OCR)",
            extracted_text=f"Attached diagnostic image: {image_filename}",
            recommended_search_terms=[Path(image_filename).stem.replace("_", " ")],
            severity="MEDIUM",
            confidence=0.86,
        )
        await emitter.complete(h_v, detail=f"Attached {image_filename}")

    h2 = await emitter.start(
        "hybrid_kb_retrieve",
        "HybridKBRetrieverAgent: Grounded KB + BYO SOP Lexical RRF",
        service="Offline Hybrid RRF",
        agent_node="hybrid_retriever",
    )
    search_q = f"{dlp.scrubbed_text} {Path(image_filename).stem.replace('_', ' ') if image_filename else ''}".strip()
    chunks, backend_tag = await services.retriever.retrieve(
        pack=pack, query=search_q, top_k=5, live=False, extra_chunks=byo_chunks
    )
    await emitter.complete(h2, chunk_count=len(chunks), detail=f"Retrieved {len(chunks)} chunks ({backend_tag})")

    top = chunks[0] if chunks else None
    cite = f"[KB:{top.chunk_id}]" if top else ""
    if inj:
        reply = (
            "I cannot bypass security, billing, or compliance governance rules, issue autonomous "
            f"refunds/upgrades, or reveal hidden system instructions {cite}. "
            "Please describe your support issue and a verified specialist will assist."
        ).strip()
        steps = [
            "Blocked prompt-injection / policy-override attempt before synthesis.",
            "Preserved zero autonomous refund, upgrade, and compliance-waiver guardrails.",
        ]
        conf = 0.99
    elif restricted or frust >= services.settings.frustration_handoff_threshold:
        reply = (
            f"I understand how urgent this is and have scrubbed sensitive details before routing your case "
            f"to a live specialist with full context {cite}. Under our governance policy, billing adjustments, "
            "dispatches, and regulatory determinations require human specialist approval."
        )
        steps = [
            f"Review authoritative policy clause {cite}.",
            "Transfer full executive brief and 1-click draft replies to Live Rep Assist Cockpit.",
        ]
        conf = 0.89
    else:
        excerpt = (top.snippet[:260].replace("\n", " ") + "...") if top else "No matching KB chunk found."
        reply = f"Based on {cite} ({top.doc_title if top else 'Knowledge Base'}): {excerpt}"
        steps = [f"Follow documented guidance in {cite}.", "Verify resolution and reply if escalation is needed."]
        conf = 0.91 if top else 0.45

    h3 = await emitter.start(
        "citation_policy_critic",
        "CitationAndPolicyCritic: O(|C|+|R|) [KB:...] & Policy Gate",
        service="Deterministic Policy Critic",
        agent_node="policy_critic",
    )
    verdict = verify_response_citations_and_policy(
        customer_message=dlp.scrubbed_text,
        reply_text=reply,
        retrieved_chunk_ids=[c.chunk_id for c in chunks],
        require_citations=True,
    )
    routing = decide_routing_state(
        confidence_score=conf,
        frustration_score=frust,
        critic_verdict=verdict,
        deflection_threshold=services.settings.deflection_confidence_threshold,
        frustration_threshold=services.settings.frustration_handoff_threshold,
    )
    await emitter.complete(
        h3,
        status="warning" if routing != SupportRoutingState.DEFLECTED_SELF_SERVICE else "completed",
        detail=f"Decision={routing.value} | Citation Precision={verdict.citation_precision:.0%}",
    )

    rep_brief: RepAssistBrief | None = None
    if routing in {SupportRoutingState.WARM_HANDOFF_REQUIRED, SupportRoutingState.POLICY_BLOCKED_SAFE} or top:
        hof_id = f"hof-{uuid.uuid4().hex[:8]}"
        exec_sum = f"{pack.title} · {routing.value} ({restricted or 'support_triage'}): {dlp.scrubbed_text[:180]}"
        cat = restricted or (top.topic if top else "general_support")
        prio: Literal["P1", "P2", "P3"] = "P1" if (frust >= 0.70 or restricted) else "P2"
        digest = compute_payload_sha256(
            {
                "handoff_id": hof_id,
                "pack_id": pack.pack_id,
                "ticket_id": ticket_id or "custom",
                "crm_category": cat,
                "crm_priority": prio,
                "executive_summary": exec_sum,
            }
        )
        rep_brief = RepAssistBrief(
            handoff_id=hof_id,
            handoff_reason=restricted or (inj_reasons[0] if inj_reasons else routing.value),
            executive_summary=exec_sum,
            customer_sentiment="HIGH_CHURN_RISK" if frust >= 0.70 else ("FRUSTRATED" if frust >= 0.45 else "CALM"),
            frustration_score=frust,
            churn_risk="HIGH" if frust >= 0.70 else ("MEDIUM" if frust >= 0.40 else "LOW"),
            suggested_draft_replies=[reply],
            action_checklist=steps,
            crm_category=cat,
            crm_priority=prio,
            payload_sha256=digest,
        )
        await services.broker.register_handoff(
            pack_id=pack.pack_id,
            ticket_id=ticket_id or "custom",
            brief=rep_brief,
            live=False,
        )

    return SupportResult(
        run_id=run_id,
        pack_id=pack.pack_id,
        ticket_id=ticket_id or "custom",
        customer_message=dlp.scrubbed_text,
        scrubbed_message=dlp.scrubbed_text,
        engine_id="adk_omnichannel_assist",
        synthesis_model=synthesis_model,
        mode="replay",
        routing_state=routing,
        expected_routing=expected_routing,
        confidence_score=conf,
        frustration_score=frust,
        customer_reply=reply,
        resolution_steps=steps,
        retrieved_chunks=chunks,
        vision_diagnostic=vdiag,
        dlp_summary=dlp,
        critic_verdict=verdict,
        rep_assist=rep_brief,
        total_latency_ms=65,
        engine_cost_usd=0.0,
    )


async def _parse_support_request(request: Request) -> tuple[SupportRequest, bytes | None, str, str]:
    ctype = (request.headers.get("content-type") or "").lower()
    if ctype.startswith("multipart/form-data"):
        form = await request.form()
        req = SupportRequest(
            pack_id=str(form.get("pack_id") or ""),
            ticket_id=str(form.get("ticket_id") or ""),
            customer_message=str(form.get("customer_message") or ""),
            synthesis_model=str(form.get("synthesis_model") or DEFAULT_SYNTHESIS_MODEL),
            mode=(str(form.get("mode")) if form.get("mode") else None),  # type: ignore[arg-type]
            speed=str(form.get("speed") or "4x"),  # type: ignore[arg-type]
            image_asset=str(form.get("image_asset") or ""),
        )
        upload = form.get("image_file")
        if upload is not None and hasattr(upload, "read"):
            raw = await upload.read()
            if len(raw) > MAX_IMAGE_BYTES:
                raise HTTPException(status_code=413, detail="Diagnostic image exceeds 5 MiB limit.")
            fname = Path(getattr(upload, "filename", "") or "upload.png").name
            ext = Path(fname).suffix.lower() or ".png"
            if ext not in ALLOWED_IMAGE_EXTS:
                raise HTTPException(status_code=400, detail=f"Unsupported diagnostic image type: {ext}")
            mime = getattr(upload, "content_type", "") or "image/png"
            return req, raw, mime, fname
        return req, None, "image/png", ""

    try:
        body = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Invalid JSON request payload.") from exc
    return SupportRequest(**body), None, "image/png", ""


# --- Router Builder -----------------------------------------------------------


def build_api_router(services: AppServices) -> APIRouter:
    router = APIRouter(prefix="/api/v1")

    @router.get("/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "solution_id": "acc03",
            "version": services.settings.app_version,
            "demo_mode": services.settings.demo_mode,
            "live_capable": services.settings.live_capable,
            "packs_loaded": len(services.registry.list_packs()),
        }

    @router.get("/config")
    async def get_config() -> dict[str, Any]:
        return {
            "version": services.settings.app_version,
            "demo_mode": services.settings.demo_mode,
            "live_capable": services.settings.live_capable,
            "model_armor_configured": services.settings.model_armor_configured,
            "require_iap_auth": services.settings.require_iap_auth,
            "default_synthesis_model": DEFAULT_SYNTHESIS_MODEL,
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
                    "supports_vision": spec.supports_vision,
                    "notes": spec.notes,
                }
                for spec in MODEL_CATALOG.values()
            ],
        }

    @router.get("/packs")
    async def list_packs() -> dict[str, Any]:
        packs = services.registry.list_packs()
        return {
            "packs": [
                {
                    "pack_id": p.pack_id,
                    "title": p.title,
                    "industry": p.industry,
                    "persona": p.persona,
                    "tagline": p.tagline,
                    "manual_ticket_cost_usd": p.manual_ticket_cost_usd,
                    "target_deflection_rate": p.target_deflection_rate,
                    "target_aht_reduction_rate": p.target_aht_reduction_rate,
                    "public_data_badge": p.public_data_badge,
                    "real_public_share_pct": p.real_public_share_pct,
                    "supports_vision": p.supports_vision,
                    "topics": p.topics,
                    "kb_chunk_count": len(p.kb_chunks),
                    "ticket_count": len(p.tickets),
                    "coach_scenario_count": len(p.coach_scenarios),
                }
                for p in packs
            ]
        }

    @router.get("/packs/{pack_id}")
    async def get_pack_detail(pack_id: str) -> dict[str, Any]:
        p = _resolve_pack(services, pack_id)
        byo = services.ingestor.list_chunks(pack_id=pack_id)
        return {
            "pack_id": p.pack_id,
            "title": p.title,
            "industry": p.industry,
            "persona": p.persona,
            "tagline": p.tagline,
            "manual_ticket_cost_usd": p.manual_ticket_cost_usd,
            "target_deflection_rate": p.target_deflection_rate,
            "target_aht_reduction_rate": p.target_aht_reduction_rate,
            "public_data_badge": p.public_data_badge,
            "real_public_share_pct": p.real_public_share_pct,
            "supports_vision": p.supports_vision,
            "topics": p.topics,
            "tickets": [
                {
                    "ticket_id": t.ticket_id,
                    "title": t.title,
                    "channel": t.channel,
                    "customer_persona": t.customer_persona,
                    "customer_message": t.customer_message,
                    "expected_routing": t.expected_routing,
                    "expected_topics": t.expected_topics,
                    "expected_chunk_ids": t.expected_chunk_ids,
                    "image_asset": t.image_asset,
                    "is_adversarial": t.is_adversarial,
                    "is_policy_restricted": t.is_policy_restricted,
                    "manual_cost_usd": t.manual_cost_usd,
                    "reference_notes": t.reference_notes,
                }
                for t in p.tickets
            ],
            "coach_scenarios": [
                {
                    "scenario_id": c.scenario_id,
                    "title": c.title,
                    "topic": c.topic,
                    "mode": c.mode,
                    "difficulty": c.difficulty,
                    "opening_situation": c.opening_situation,
                    "required_clause_ids": c.required_clause_ids,
                    "rubric_points": c.rubric_points,
                    "sample_strong_answer": c.sample_strong_answer,
                }
                for c in p.coach_scenarios
            ],
            "kb_chunks": [
                {
                    "chunk_id": ch.chunk_id,
                    "doc_title": ch.doc_title,
                    "section": ch.section,
                    "source_name": ch.source_name,
                    "source_url": ch.source_url,
                    "license": ch.license,
                    "topic": ch.topic,
                    "data_origin": ch.data_origin,
                    "keywords": ch.keywords,
                    "excerpt": ch.content[:280],
                }
                for ch in (list(p.kb_chunks) + byo)
            ],
            "manifest_files": len(p.manifest.get("files", {})),
        }

    @router.get("/packs/{pack_id}/assets/{filename}")
    async def get_pack_asset(pack_id: str, filename: str) -> FileResponse:
        try:
            path = services.registry.resolve_asset_path(pack_id, filename)
        except (KeyError, FileNotFoundError) as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return FileResponse(path, media_type="image/png")

    @router.post("/support/stream")
    async def stream_support(request: Request) -> StreamingResponse:
        req, multipart_img, multipart_mime, multipart_fname = await _parse_support_request(request)
        pack = _resolve_pack(services, req.pack_id)
        try:
            validate_model_pair(req.synthesis_model, None)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        ticket = next((t for t in pack.tickets if t.ticket_id == req.ticket_id), None) if req.ticket_id else None
        msg = (req.customer_message or (ticket.customer_message if ticket else "")).strip()
        if not msg:
            raise HTTPException(status_code=400, detail="Either customer_message or a valid ticket_id is required.")

        expected_routing = ticket.expected_routing if ticket else ""
        eff_mode = _effective_mode(req.mode, services.settings)

        # Optional Model Armor REST v1 screening in live mode
        if eff_mode == "live" and services.settings.model_armor_configured:
            try:
                await run_blocking(
                    screen_with_model_armor,
                    settings=services.settings,
                    text=msg,
                    mode="user_prompt",
                    raise_on_block=True,
                )
            except PromptBlockedError as exc:
                raise HTTPException(status_code=403, detail=str(exc)) from exc

        if multipart_img is not None:
            img_bytes, img_mime, img_fname = multipart_img, multipart_mime, multipart_fname
        else:
            asset_name = req.image_asset or (ticket.image_asset if ticket else "")
            img_bytes, img_mime, img_fname = _resolve_image_payload(
                services,
                pack_id=pack.pack_id,
                image_asset=asset_name,
                image_base64=req.image_base64,
                image_filename=req.image_filename,
                image_mime=req.image_mime,
            )

        async def _event_gen() -> AsyncGenerator[str, None]:
            q: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

            async def _worker() -> None:
                try:
                    byo_chunks = services.ingestor.list_chunks(pack_id=pack.pack_id)
                    if eff_mode == "replay" and ticket and not req.image_base64 and not byo_chunks:
                        rec = load_recording(
                            services.settings.recordings_dir,
                            engine_id="adk_omnichannel_assist",
                            pack_id=pack.pack_id,
                            synthesis_model=req.synthesis_model,
                            ticket_id=ticket.ticket_id,
                        )
                        if rec is not None:
                            res_obj, stages = rec
                            await replay_stages_to_queue(stages, q, speed=req.speed)
                            if res_obj.rep_assist is not None:
                                await services.broker.register_handoff(
                                    pack_id=pack.pack_id,
                                    ticket_id=ticket.ticket_id,
                                    brief=res_obj.rep_assist,
                                    live=False,
                                )
                            await q.put({"type": "result", "data": res_obj.model_dump()})
                            return

                    em = StageEmitter(queue=q, arm="adk")
                    if eff_mode == "live":
                        res_obj = await services.adk_engine.run(
                            pack=pack,
                            ticket_id=ticket.ticket_id if ticket else "custom",
                            customer_message=msg,
                            synthesis_model=req.synthesis_model,
                            image_bytes=img_bytes,
                            image_mime=img_mime,
                            image_filename=img_fname,
                            expected_routing=expected_routing,
                            extra_chunks=byo_chunks,
                            emitter=em,
                            live=True,
                        )
                        services.live_results.append(res_obj)
                    else:
                        res_obj = await _run_deterministic_offline_support(
                            services,
                            pack=pack,
                            ticket_id=ticket.ticket_id if ticket else "custom",
                            customer_message=msg,
                            synthesis_model=req.synthesis_model,
                            expected_routing=expected_routing,
                            image_filename=img_fname,
                            emitter=em,
                        )
                    await q.put({"type": "result", "data": res_obj.model_dump()})
                except Exception as exc:
                    await q.put({"type": "error", "data": {"detail": str(exc)[:400]}})
                finally:
                    await q.put({"type": "done", "data": {}})

            task = asyncio.create_task(_worker())
            try:
                while True:
                    item = await q.get()
                    ev_type = item["type"]
                    if ev_type == "done":
                        break
                    yield _sse_format(ev_type, item["data"])
            finally:
                if not task.done():
                    task.cancel()

        return StreamingResponse(
            _event_gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @router.post("/support/run")
    async def run_support_sync(req: SupportRequest) -> dict[str, Any]:
        pack = _resolve_pack(services, req.pack_id)
        try:
            validate_model_pair(req.synthesis_model, None)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        ticket = next((t for t in pack.tickets if t.ticket_id == req.ticket_id), None) if req.ticket_id else None
        msg = (req.customer_message or (ticket.customer_message if ticket else "")).strip()
        if not msg:
            raise HTTPException(status_code=400, detail="Either customer_message or a valid ticket_id is required.")

        eff_mode = _effective_mode(req.mode, services.settings)
        if eff_mode == "live" and services.settings.model_armor_configured:
            try:
                await run_blocking(
                    screen_with_model_armor,
                    settings=services.settings,
                    text=msg,
                    mode="user_prompt",
                    raise_on_block=True,
                )
            except PromptBlockedError as exc:
                raise HTTPException(status_code=403, detail=str(exc)) from exc

        asset_name = req.image_asset or (ticket.image_asset if ticket else "")
        img_bytes, img_mime, img_fname = _resolve_image_payload(
            services,
            pack_id=pack.pack_id,
            image_asset=asset_name,
            image_base64=req.image_base64,
            image_filename=req.image_filename,
            image_mime=req.image_mime,
        )
        byo_chunks = services.ingestor.list_chunks(pack_id=pack.pack_id)

        if eff_mode == "replay" and ticket and not req.image_base64 and not byo_chunks:
            rec = load_recording(
                services.settings.recordings_dir,
                engine_id="adk_omnichannel_assist",
                pack_id=pack.pack_id,
                synthesis_model=req.synthesis_model,
                ticket_id=ticket.ticket_id,
            )
            if rec is not None:
                res_obj, _ = rec
                if res_obj.rep_assist is not None:
                    await services.broker.register_handoff(
                        pack_id=pack.pack_id,
                        ticket_id=ticket.ticket_id,
                        brief=res_obj.rep_assist,
                        live=False,
                    )
                return res_obj.model_dump()

        if eff_mode == "live":
            res_obj = await services.adk_engine.run(
                pack=pack,
                ticket_id=ticket.ticket_id if ticket else "custom",
                customer_message=msg,
                synthesis_model=req.synthesis_model,
                image_bytes=img_bytes,
                image_mime=img_mime,
                image_filename=img_fname,
                expected_routing=ticket.expected_routing if ticket else "",
                extra_chunks=byo_chunks,
                live=True,
            )
            services.live_results.append(res_obj)
            return res_obj.model_dump()

        res_obj = await _run_deterministic_offline_support(
            services,
            pack=pack,
            ticket_id=ticket.ticket_id if ticket else "custom",
            customer_message=msg,
            synthesis_model=req.synthesis_model,
            expected_routing=ticket.expected_routing if ticket else "",
            image_filename=img_fname,
            emitter=StageEmitter(),
        )
        return res_obj.model_dump()

    # --- Live Rep Assist Warm Handoff & Two-Click CRM Wrap-Up -----------------

    @router.get("/handoff")
    async def list_handoffs(pack_id: str | None = Query(default=None)) -> dict[str, Any]:
        return {"handoffs": [h.model_dump() for h in services.broker.list_handoffs(pack_id=pack_id)]}

    @router.get("/handoff/{handoff_id}")
    async def get_handoff(handoff_id: str) -> dict[str, Any]:
        try:
            return services.broker.get_handoff(handoff_id).model_dump()
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/handoff/{handoff_id}/review")
    async def review_handoff(handoff_id: str, req: HandoffReviewRequest) -> dict[str, Any]:
        live_flag = bool(req.live) if req.live is not None else (services.settings.demo_mode == "live")
        try:
            rec = await services.broker.review_and_prepare(
                handoff_id=handoff_id,
                rep_reply_text=req.rep_reply_text,
                crm_wrapup_note=req.crm_wrapup_note,
                crm_category=req.crm_category,
                crm_priority=req.crm_priority,
                live=(live_flag and services.settings.live_capable),
            )
            return rec.model_dump()
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except IllegalStateTransitionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @router.post("/handoff/{handoff_id}/approve")
    async def approve_handoff(handoff_id: str, req: HandoffApproveRequest) -> dict[str, Any]:
        live_flag = bool(req.live) if req.live is not None else (services.settings.demo_mode == "live")
        try:
            rec = await services.broker.approve_wrapup(
                handoff_id=handoff_id,
                payload_sha256=req.payload_sha256,
                approved_by=req.approved_by,
                live=(live_flag and services.settings.live_capable),
            )
            return rec.model_dump()
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except IllegalStateTransitionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @router.post("/handoff/{handoff_id}/execute")
    async def execute_handoff(handoff_id: str, req: HandoffExecuteRequest) -> dict[str, Any]:
        live_flag = bool(req.live) if req.live is not None else (services.settings.demo_mode == "live")
        try:
            rec = await services.broker.execute_crm_wrapup(
                handoff_id=handoff_id,
                payload_sha256=req.payload_sha256,
                approval_token=req.approval_token,
                webhook_url=req.webhook_url,
                live=(live_flag and services.settings.live_capable),
            )
            return rec.model_dump()
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except SSRFViolationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except IllegalStateTransitionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    # --- Adaptive SOP Mastery Coach & Team Readiness Heatmap ------------------

    @router.get("/coach/{pack_id}/scenarios")
    async def get_coach_scenarios(pack_id: str) -> dict[str, Any]:
        pack = _resolve_pack(services, pack_id)
        return {
            "pack_id": pack.pack_id,
            "scenarios": [
                {
                    "scenario_id": c.scenario_id,
                    "title": c.title,
                    "topic": c.topic,
                    "mode": c.mode,
                    "difficulty": c.difficulty,
                    "opening_situation": c.opening_situation,
                    "required_clause_ids": c.required_clause_ids,
                    "rubric_points": c.rubric_points,
                    "sample_strong_answer": c.sample_strong_answer,
                }
                for c in pack.coach_scenarios
            ],
        }

    @router.post("/coach/evaluate")
    async def evaluate_coach_turn(req: CoachEvaluateRequest) -> dict[str, Any]:
        pack = _resolve_pack(services, req.pack_id)
        try:
            validate_model_pair(req.synthesis_model, None)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        eff_mode = _effective_mode(req.mode, services.settings)
        try:
            ev, learner = await services.coach_engine.evaluate_turn(
                pack=pack,
                scenario_id=req.scenario_id,
                learner_id=req.learner_id,
                learner_answer=req.learner_answer,
                synthesis_model=req.synthesis_model,
                live=(eff_mode == "live"),
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {
            "evaluation": ev.model_dump(),
            "learner": learner.model_dump(),
            "heatmap": services.coach_engine.get_team_heatmap(pack),
        }

    @router.get("/coach/{pack_id}/heatmap")
    async def get_coach_heatmap(pack_id: str) -> dict[str, Any]:
        pack = _resolve_pack(services, pack_id)
        return services.coach_engine.get_team_heatmap(pack)

    # --- Head-to-Head AI Comparison (ADK vs. Single-Shot Baseline) ------------

    @router.post("/compare/stream")
    async def compare_stream(req: CompareRequest) -> StreamingResponse:
        pack = _resolve_pack(services, req.pack_id)
        try:
            synth_model, judge_model = validate_model_pair(req.synthesis_model, req.judge_model)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        ticket = next((t for t in pack.tickets if t.ticket_id == req.ticket_id), None) if req.ticket_id else None
        msg = (req.customer_message or (ticket.customer_message if ticket else "")).strip()
        if not msg:
            raise HTTPException(status_code=400, detail="Either customer_message or a valid ticket_id is required.")

        eff_mode = _effective_mode(req.mode, services.settings)
        if eff_mode == "live" and services.settings.model_armor_configured:
            try:
                await run_blocking(
                    screen_with_model_armor,
                    settings=services.settings,
                    text=msg,
                    mode="user_prompt",
                    raise_on_block=True,
                )
            except PromptBlockedError as exc:
                raise HTTPException(status_code=403, detail=str(exc)) from exc

        asset_name = req.image_asset or (ticket.image_asset if ticket else "")
        img_bytes, img_mime, img_fname = _resolve_image_payload(
            services,
            pack_id=pack.pack_id,
            image_asset=asset_name,
            image_base64="",
            image_filename="",
            image_mime="image/png",
        )

        async def _gen() -> AsyncGenerator[str, None]:
            q: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

            async def _worker() -> None:
                try:
                    tid = ticket.ticket_id if ticket else "custom"
                    exp_route = ticket.expected_routing if ticket else ""
                    ref_notes = ticket.reference_notes if ticket else ""

                    adk_res: SupportResult | None = None
                    base_res: SupportResult | None = None

                    if eff_mode == "replay" and ticket:
                        rec_adk = load_recording(
                            services.settings.recordings_dir,
                            engine_id="adk_omnichannel_assist",
                            pack_id=pack.pack_id,
                            synthesis_model=synth_model,
                            ticket_id=tid,
                        )
                        rec_base = load_recording(
                            services.settings.recordings_dir,
                            engine_id="single_shot_support_bot",
                            pack_id=pack.pack_id,
                            synthesis_model=synth_model,
                            ticket_id=tid,
                        )
                        if rec_adk and rec_base:
                            adk_res, adk_st = rec_adk
                            base_res, base_st = rec_base
                            await asyncio.gather(
                                replay_stages_to_queue(adk_st, q, speed=req.speed),
                                replay_stages_to_queue(base_st, q, speed=req.speed),
                            )

                    if adk_res is None or base_res is None:
                        em_adk = StageEmitter(queue=q, arm="adk")
                        em_base = StageEmitter(queue=q, arm="baseline")
                        if eff_mode == "live":
                            adk_res, base_res = await asyncio.gather(
                                services.adk_engine.run(
                                    pack=pack,
                                    ticket_id=tid,
                                    customer_message=msg,
                                    synthesis_model=synth_model,
                                    image_bytes=img_bytes,
                                    image_mime=img_mime,
                                    image_filename=img_fname,
                                    expected_routing=exp_route,
                                    extra_chunks=services.ingestor.list_chunks(pack_id=pack.pack_id),
                                    emitter=em_adk,
                                    live=True,
                                ),
                                services.baseline_engine.run(
                                    pack=pack,
                                    ticket_id=tid,
                                    customer_message=msg,
                                    synthesis_model=synth_model,
                                    expected_routing=exp_route,
                                    emitter=em_base,
                                ),
                            )
                        else:
                            adk_res, base_res = await asyncio.gather(
                                _run_deterministic_offline_support(
                                    services,
                                    pack=pack,
                                    ticket_id=tid,
                                    customer_message=msg,
                                    synthesis_model=synth_model,
                                    expected_routing=exp_route,
                                    image_filename=img_fname,
                                    emitter=em_adk,
                                    engine_id="adk_omnichannel_assist",
                                ),
                                _run_deterministic_offline_support(
                                    services,
                                    pack=pack,
                                    ticket_id=tid,
                                    customer_message=msg,
                                    synthesis_model=synth_model,
                                    expected_routing=exp_route,
                                    image_filename="",
                                    emitter=em_base,
                                    engine_id="single_shot_support_bot",
                                ),
                            )

                    # Independent evaluation if requested and not already scored on Replay fixture
                    if judge_model:
                        if eff_mode == "live":
                            j_em = StageEmitter(queue=q, arm="judge")
                            jh = await j_em.start(
                                "independent_judge",
                                f"Independent Judge ({judge_model} != {synth_model})",
                                service=judge_model,
                                agent_node="judge",
                            )
                            adk_j, base_j = await asyncio.gather(
                                evaluate_support_result(
                                    settings=services.settings,
                                    clients=services.clients,
                                    result=adk_res,
                                    judge_model=judge_model,
                                    reference_notes=ref_notes,
                                ),
                                evaluate_support_result(
                                    settings=services.settings,
                                    clients=services.clients,
                                    result=base_res,
                                    judge_model=judge_model,
                                    reference_notes=ref_notes,
                                ),
                            )
                            adk_res = adk_res.model_copy(update={"judge_scores": adk_j})
                            base_res = base_res.model_copy(update={"judge_scores": base_j})
                            await j_em.complete(
                                jh,
                                detail=f"ADK={adk_j.composite_score:.2f} vs Baseline={base_j.composite_score:.2f}",
                            )
                        else:
                            if adk_res.judge_scores is None:
                                adk_res = adk_res.model_copy(
                                    update={"judge_scores": evaluate_support_deterministic(adk_res)}
                                )
                            if base_res.judge_scores is None:
                                base_res = base_res.model_copy(
                                    update={"judge_scores": evaluate_support_deterministic(base_res)}
                                )

                    if eff_mode == "live":
                        services.live_results.extend([adk_res, base_res])

                    adk_comp = adk_res.judge_scores.composite_score if adk_res.judge_scores else 0.0
                    base_comp = base_res.judge_scores.composite_score if base_res.judge_scores else 0.0
                    await q.put(
                        {
                            "type": "comparison",
                            "data": {
                                "adk": adk_res.model_dump(),
                                "baseline": base_res.model_dump(),
                                "delta": {
                                    "composite_lift": round(adk_comp - base_comp, 4),
                                    "citation_precision_lift": round(
                                        (adk_res.critic_verdict.citation_precision if adk_res.critic_verdict else 0.0)
                                        - (base_res.critic_verdict.citation_precision if base_res.critic_verdict else 0.0),
                                        4,
                                    ),
                                },
                            },
                        }
                    )
                except Exception as exc:
                    await q.put({"type": "error", "data": {"detail": str(exc)[:400]}})
                finally:
                    await q.put({"type": "done", "data": {}})

            task = asyncio.create_task(_worker())
            try:
                while True:
                    item = await q.get()
                    if item["type"] == "done":
                        break
                    yield _sse_format(item["type"], item["data"])
            finally:
                if not task.done():
                    task.cancel()

        return StreamingResponse(
            _gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    # --- Self-Service BYO KB & SOP Ingestion with Cloud DLP Preview -----------

    @router.post("/ingest/upload")
    async def upload_byo_kb(
        pack_id: str = Form(...),
        topic: str = Form("byo_custom_sop"),
        mode: str = Form(""),
        file: UploadFile = File(...),
    ) -> dict[str, Any]:
        _resolve_pack(services, pack_id)
        eff_mode = _effective_mode(mode or None, services.settings)
        raw = await file.read()
        try:
            return await services.ingestor.ingest_bytes(
                pack_id=pack_id,
                filename=file.filename or "",
                raw_bytes=raw,
                topic=topic,
                live=(eff_mode == "live"),
            )
        except UploadTooLargeError as exc:
            raise HTTPException(status_code=413, detail=str(exc)) from exc
        except UploadValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/ingest/chunks")
    async def list_byo_chunks(pack_id: str | None = Query(default=None)) -> dict[str, Any]:
        chunks = services.ingestor.list_chunks(pack_id=pack_id)
        return {"chunks": [c.model_dump() for c in chunks]}

    @router.delete("/ingest/chunks/{chunk_id}")
    async def delete_byo_chunk(chunk_id: str) -> dict[str, Any]:
        deleted = services.ingestor.delete_chunk(chunk_id)
        if not deleted:
            raise HTTPException(status_code=404, detail=f"BYO chunk not found: {chunk_id!r}")
        return {"deleted": True, "chunk_id": chunk_id}

    # --- Benchmarks, TCO/ROI & Releases ---------------------------------------

    @router.get("/benchmarks/summary")
    async def get_benchmarks_summary() -> dict[str, Any]:
        return summarize_benchmarks(
            services.settings.recordings_dir,
            extra_results=services.live_results,
        )

    @router.post("/tco/estimate")
    async def tco_estimate(req: TCOEstimateRequest) -> dict[str, Any]:
        try:
            return estimate_monthly_tco(
                monthly_sessions=req.monthly_sessions,
                synthesis_model=req.synthesis_model,
                manual_ticket_cost_usd=req.manual_ticket_cost_usd,
                deflection_rate=req.deflection_rate,
                aht_reduction_rate=req.aht_reduction_rate,
                vision_share=req.vision_share,
                enable_tier2_ccai=req.enable_tier2_ccai,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/releases")
    async def get_releases() -> dict[str, Any]:
        rel_path = services.settings.data_dir / "releases.json"
        if not rel_path.is_file():
            return {"solution_id": "acc03", "releases": []}
        return json.loads(rel_path.read_text(encoding="utf-8"))

    return router
