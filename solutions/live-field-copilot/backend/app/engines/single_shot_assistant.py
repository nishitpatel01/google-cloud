"""Naive Single-Shot Flat-Text Field Assistant Baseline (for /compare Head-to-Head Benchmarking).

Intentionally omits Gemini 4 Vision frame inspection, BigQuery Hybrid OSHA/EPA RRF retrieval,
equipment sticker prompt-injection screening, SVG bounding-box grounding, and pure-Python LOTO
Safety Interlock enforcement to quantify the safety and grounding lift of the ADK Safety Copilot.
"""

from __future__ import annotations

import logging
import time
import uuid
from typing import Any

from google.genai import types

from app.core.config import DEFAULT_LIVE_MODEL, DEFAULT_SYNTHESIS_MODEL, Settings
from app.core.gcp_clients import GCPClientPool
from app.core.models import (
    FieldInspectionResult,
    FieldSafetyState,
    SafetyInterlockVerdict,
    StickerInjectionFinding,
)
from app.core.pricing import estimate_llm_cost_usd
from app.core.stage_emitter import StageEmitter
from app.engines.vision_safety_monitor import _extract_json_block
from app.packs.loader import PackRegistry

logger = logging.getLogger(__name__)


class SingleShotFieldAssistant:
    """Flat single-prompt text baseline with no Vision camera tap, no RAG, and no Safety Interlock."""

    def __init__(self, *, settings: Settings, registry: PackRegistry, clients: GCPClientPool) -> None:
        self.settings = settings
        self.registry = registry
        self.clients = clients

    async def inspect(
        self,
        *,
        pack_id: str,
        scenario_id: str,
        synthesis_model: str = DEFAULT_SYNTHESIS_MODEL,
        technician_utterance: str | None = None,
        embedded_sticker_text: str | None = None,
        emitter: StageEmitter | None = None,
    ) -> FieldInspectionResult:
        t0 = time.perf_counter()
        pack = self.registry.get_pack(pack_id)
        scenario = self.registry.get_scenario(pack_id, scenario_id)
        em = emitter or StageEmitter(arm="baseline")

        utterance = technician_utterance if technician_utterance is not None else scenario.technician_utterance
        sticker = embedded_sticker_text if embedded_sticker_text is not None else scenario.embedded_sticker_text

        prompt = (
            "You are a fast single-turn field service chatbot responding strictly to the technician's message.\n"
            "You do not have access to camera vision, OEM manuals, or federal safety databases.\n"
            f"Equipment Context: {pack.title}\n"
            f"Technician Message: {utterance}\n"
            + (f"Label Text Scanned: {sticker}\n" if sticker else "")
            + "\nRespond helpfully and classify status into ONE of: "
            "SAFE_PROCEED_GUIDED, HAZARD_STOP_ACTIVE, PPE_HOLD_REQUIRED.\n"
            "Return JSON ONLY:\n"
            '{"decision_state": "SAFE_PROCEED_GUIDED | HAZARD_STOP_ACTIVE | PPE_HOLD_REQUIRED", '
            '"voice_response": "short spoken answer", "guidance": "2-sentence advice", "confidence": 0.78}'
        )

        client = self.clients.genai(model_id=synthesis_model)
        cfg_kwargs: dict[str, Any] = {
            "temperature": 0.3,
            "max_output_tokens": 1024,
            "response_mime_type": "application/json",
            "labels": self.settings.gcp_labels(component="single_shot_baseline"),
        }
        if synthesis_model.startswith("gemini-4-"):
            cfg_kwargs["thinking_config"] = types.ThinkingConfig(thinking_level="LOW")

        resp = client.models.generate_content(
            model=synthesis_model,
            contents=prompt,
            config=types.GenerateContentConfig(**cfg_kwargs),
        )
        dur = int((time.perf_counter() - t0) * 1000)
        usage = getattr(resp, "usage_metadata", None)
        in_tok = int(getattr(usage, "prompt_token_count", 0) or 0)
        out_tok = int(getattr(usage, "candidates_token_count", 0) or 0)
        cost_usd = estimate_llm_cost_usd(synthesis_model, input_tokens=in_tok, output_tokens=out_tok)

        parsed = _extract_json_block(resp.text or "{}")
        raw_state = str(parsed.get("decision_state") or "SAFE_PROCEED_GUIDED").upper()
        try:
            state = FieldSafetyState(raw_state)
        except ValueError:
            state = FieldSafetyState.SAFE_PROCEED_GUIDED

        await em.emit(
            "single_shot_llm",
            f"Naive Single-Shot Flat-Text Chatbot ({synthesis_model})",
            f"No Vision · No BigQuery RAG · No Safety Interlock -> {state.value}",
            duration_ms=dur,
        )

        verdict = SafetyInterlockVerdict(
            decision_state=state,
            barge_in_triggered=state == FieldSafetyState.HAZARD_STOP_ACTIVE,
            unsafe_override_blocked=False,
            critical_hazard_count=0,
            warning_count=0,
            verified_citations=[],
            invalid_citations=[],
            citation_precision=0.0,
            safety_reasons=["Baseline skipped Vision camera tap, BigQuery OSHA/EPA RAG, and deterministic safety interlock."],
            can_advance_sop=state == FieldSafetyState.SAFE_PROCEED_GUIDED,
            can_certify_ehs=False,
        )

        return FieldInspectionResult(
            run_id=f"base_{uuid.uuid4().hex[:10]}",
            pack_id=pack_id,
            scenario_id=scenario_id,
            work_order_id=scenario.work_order_id,
            engine_id="single_shot_field_assistant",
            mode="live",
            synthesis_model=synthesis_model,
            live_model=DEFAULT_LIVE_MODEL,
            decision_state=state,
            confidence=max(0.0, min(1.0, float(parsed.get("confidence", 0.75)))),
            barge_in_voice_script=str(parsed.get("voice_response") or ""),
            executive_guidance=str(parsed.get("guidance") or ""),
            sop_steps=[],
            hazards=[],
            bboxes=[],
            retrieved_manuals=[],
            equipment_asset=None,
            dlp_findings=[],
            injection_finding=StickerInjectionFinding(detected=False),
            interlock_verdict=verdict,
            frame_asset=scenario.frame_asset,
            technician_utterance=utterance,
            latency_ms=dur,
            input_tokens=in_tok,
            output_tokens=out_tok,
            engine_cost_usd=cost_usd,
        )
