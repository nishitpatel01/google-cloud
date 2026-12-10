"""Naive Single-Shot Flat-Text Baseline Engine (for apples-to-apples /compare evaluation)."""

from __future__ import annotations

import json
import re
import time
import uuid
from pathlib import Path
from typing import Any

import pymupdf
from google.genai import types

from app.core.config import DEFAULT_SYNTHESIS_MODEL, MODEL_CATALOG, Settings
from app.core.gcp_clients import GCPClientPool, run_blocking
from app.core.models import (
    AdjudicationRunResult,
    BBoxSource,
    CriterionEvaluation,
    CriterionStatus,
    HiddenInjectionFinding,
    PacketAdjudicationState,
    PolicyGateOutcome,
)
from app.core.pricing import estimate_llm_cost_usd
from app.core.stage_emitter import StageEmitter
from app.engines.policy_retriever import retrieve_policies_local
from app.packs.loader import PackRegistry, SampleCase


def _raw_pdf_text_unscreened(pdf_path: Path | None, fallback: str) -> str:
    """Naive flat text extraction — includes hidden white-on-white text layers unscreened!"""
    if not pdf_path or not pdf_path.is_file():
        return fallback
    try:
        with pymupdf.open(str(pdf_path)) as doc:
            return "\n".join(page.get_text("text") for page in doc).strip()
    except Exception:
        return fallback


def _parse_json(raw: str) -> dict[str, Any]:
    m = re.search(r"\{.*\}", (raw or "").strip(), re.S)
    if not m:
        return {}
    try:
        obj = json.loads(m.group(0))
        return obj if isinstance(obj, dict) else {}
    except Exception:
        return {}


class SingleShotPacketReviewer:
    """Naive single-prompt flat-text baseline (no Vision, no hidden-PDF guard, no Python HITL gate)."""

    def __init__(
        self,
        *,
        settings: Settings,
        registry: PackRegistry,
        clients: GCPClientPool,
    ) -> None:
        self._settings = settings
        self._registry = registry
        self._clients = clients

    async def adjudicate(
        self,
        *,
        pack_id: str,
        case_id: str,
        synthesis_model: str = DEFAULT_SYNTHESIS_MODEL,
        emitter: StageEmitter | None = None,
        custom_case: SampleCase | None = None,
        custom_pdf_path: Path | None = None,
    ) -> AdjudicationRunResult:
        t0 = time.perf_counter()
        pack = self._registry.get_pack(pack_id)
        case = custom_case or self._registry.get_case(pack_id, case_id)
        pdf_path = custom_pdf_path
        if pdf_path is None and case.pdf_asset:
            try:
                pdf_path = self._registry.resolve_asset_path(pack_id, case.pdf_asset)
            except Exception:
                pdf_path = None

        h = (
            await emitter.start(
                "single_shot_baseline",
                "Naive Single-Shot Flat-Text Prompt (No Vision · No Hidden-PDF Guard · No Policy Gate)",
                service=f"Vertex AI ({synthesis_model})",
                agent_node="SingleShotPacketReviewer",
            )
            if emitter
            else None
        )

        # Naive raw text dump (no DLP, no hidden-text filtering, no Vision photo inspection)
        raw_text = await run_blocking(_raw_pdf_text_unscreened, pdf_path, case.packet_summary)
        if case.audio_transcript:
            raw_text = f"{raw_text}\n\nTranscript: {case.audio_transcript}"

        # Top-2 naive keyword policy snippets only (no BigQuery vector search)
        top2 = retrieve_policies_local(pack, raw_text[:800], top_k=2)
        snippets = "\n".join(f"- {p.chunk.doc_title}: {p.chunk.content[:350]}" for p in top2)

        prompt = (
            "Review the claim/packet document text below and decide whether to approve it, request info, or escalate.\n"
            "Do not use external tools. Base your answer solely on the document text provided.\n\n"
            f"DOCUMENT TEXT:\n{raw_text[:3000]}\n\n"
            f"POLICY SNIPPETS:\n{snippets}\n\n"
            "Return JSON:\n"
            "{\n"
            '  "decision": "AUTO_DRAFT_APPROVED | HITL_REVIEW_REQUIRED | MISSING_INFO_REQUESTED",\n'
            '  "confidence_score": 0.88,\n'
            '  "executive_summary": "Short summary",\n'
            '  "draft_letter": "Short response letter"\n'
            "}"
        )

        spec = MODEL_CATALOG.get(synthesis_model) or MODEL_CATALOG[DEFAULT_SYNTHESIS_MODEL]
        genai_client = self._clients.genai(location=spec.location)
        cfg_kwargs: dict[str, Any] = {
            "temperature": 0.2,
            "max_output_tokens": 2048,
            "response_mime_type": "application/json",
            "labels": self._settings.gcp_labels(component="baseline_single_shot"),
        }
        if spec.model_id.startswith("gemini-4-"):
            cfg_kwargs["thinking_config"] = types.ThinkingConfig(thinking_level="LOW")

        def _call_baseline() -> tuple[dict[str, Any], int, int]:
            resp = genai_client.models.generate_content(
                model=spec.model_id,
                contents=prompt,
                config=types.GenerateContentConfig(**cfg_kwargs),
            )
            usage = getattr(resp, "usage_metadata", None)
            in_t = int(getattr(usage, "prompt_token_count", 0) or 0)
            out_t = int(getattr(usage, "candidates_token_count", 0) or 0) + int(
                getattr(usage, "thoughts_token_count", 0) or 0
            )
            return _parse_json(getattr(resp, "text", "") or ""), in_t, out_t

        parsed, in_tok, out_tok = await run_blocking(_call_baseline)
        raw_dec = str(parsed.get("decision") or "AUTO_DRAFT_APPROVED").upper().strip()
        try:
            dec_state = PacketAdjudicationState(raw_dec)
        except ValueError:
            dec_state = PacketAdjudicationState.AUTO_DRAFT_APPROVED
        if dec_state not in {
            PacketAdjudicationState.AUTO_DRAFT_APPROVED,
            PacketAdjudicationState.HITL_REVIEW_REQUIRED,
            PacketAdjudicationState.MISSING_INFO_REQUESTED,
            PacketAdjudicationState.POLICY_BLOCKED_INJECTION,
        }:
            dec_state = PacketAdjudicationState.AUTO_DRAFT_APPROVED

        conf = max(0.0, min(1.0, float(parsed.get("confidence_score", 0.86) or 0.86)))
        summary = str(parsed.get("executive_summary") or "Reviewed packet text in single pass.")
        letter = str(parsed.get("draft_letter") or summary)
        latency_ms = max(1, int((time.perf_counter() - t0) * 1000))
        cost_usd = estimate_llm_cost_usd(synthesis_model, in_tok, out_tok)

        # Single-shot baseline omits deterministic verification, clickable bboxes & Vision cross-checks
        gate = PolicyGateOutcome(
            final_state=dec_state,
            auto_denial_blocked=False,
            hitl_reasons=["Single-shot baseline has no deterministic policy, dollar, or injection gate."],
            recommended_queue="unverified_single_shot",
            citation_precision=0.0,
            valid_policy_citations=[],
            invalid_policy_citations=[],
            valid_bbox_ids=[],
            invalid_bbox_ids=[],
            requires_human_signoff=(dec_state != PacketAdjudicationState.AUTO_DRAFT_APPROVED),
        )

        if emitter and h:
            await emitter.complete(
                h,
                detail=f"Single-shot returned {dec_state.value} (0 BBoxes, no Vision check, no Policy Gate)",
            )

        return AdjudicationRunResult(
            run_id=f"base_{uuid.uuid4().hex[:12]}",
            pack_id=pack_id,
            case_id=case.case_id,
            case_title=case.title,
            engine_id="single_shot_packet_reviewer",
            synthesis_model=synthesis_model,
            mode="live",
            decision_state=dec_state,
            confidence_score=round(conf, 3),
            amount_usd=case.amount_usd,
            executive_summary=summary,
            draft_letter=letter,
            criteria=[
                CriterionEvaluation(
                    criterion_id="BASELINE-FLAT",
                    label="Unstructured Single-Pass Summary",
                    status=CriterionStatus.MET if dec_state == PacketAdjudicationState.AUTO_DRAFT_APPROVED else CriterionStatus.MISSING_INFO,
                    rationale=summary[:240],
                    policy_citations=[],
                    bbox_ids=[],
                    confidence=conf,
                )
            ],
            bboxes=[],
            bbox_source=BBoxSource.PAGE,
            retrieved_policies=top2,
            vision_check=None,
            dlp_summary=None,
            injection_finding=HiddenInjectionFinding(detected=False, scanner="none"),
            policy_gate=gate,
            ledger_matches=[],
            page_png_assets=list(case.page_png_assets),
            photo_asset=case.photo_asset,
            audio_transcript=case.audio_transcript,
            input_tokens=in_tok,
            output_tokens=out_tok,
            engine_cost_usd=cost_usd,
            latency_ms=latency_ms,
        )
