"""Naive Single-Shot Vision Baseline (for /compare Head-to-Head Benchmarking in STR-10).

Intentionally omits the deterministic pre-LLM image-quality gate, Cloud Vision API v1 OCR,
BigQuery Hybrid eCFR RRF, sticker/note prompt-injection screening, and the pure-Python
allow_critical_auto_pass=False disposition gate to quantify the lift of the ADK QC Pipeline.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from typing import Any

from google.genai import types

from app.core.config import DEFAULT_SYNTHESIS_MODEL, Settings
from app.core.gcp_clients import GCPClientPool
from app.core.image_quality import detect_image_format
from app.core.models import (
    CloudVisionResult,
    DefectSeverity,
    DetectedDefect,
    ImageQualityMetrics,
    InjectionFinding,
    QCDispositionState,
    QCGateVerdict,
    QCInspectionResult,
)
from app.core.pricing import estimate_llm_cost_usd
from app.core.qc_gate import compute_mean_bbox_iou
from app.core.stage_emitter import StageEmitter
from app.engines.vision_client import extract_json_block, normalize_bbox
from app.packs.loader import PackRegistry

logger = logging.getLogger(__name__)


class SingleShotVisionBaseline:
    """Flat single-prompt multimodal vision baseline with no pre-gate, OCR, RAG, or QC gate."""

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
        use_mitigated: bool = False,
        operator_note: str | None = None,
        inspector_prompt: str | None = None,
        image_bytes: bytes | None = None,
        emitter: StageEmitter | None = None,
    ) -> QCInspectionResult:
        t0 = time.perf_counter()
        pack = self.registry.get_pack(pack_id)
        scenario = self.registry.get_scenario(pack_id, scenario_id)
        em = emitter or StageEmitter(arm="baseline")

        asset = (
            scenario.mitigated_image_asset
            if (use_mitigated and scenario.mitigated_image_asset)
            else scenario.image_asset
        )
        raw_bytes = (
            image_bytes
            if image_bytes is not None
            else await asyncio.to_thread(self.registry.resolve_pack_file(pack_id, asset).read_bytes)
        )
        _, mime_type = detect_image_format(raw_bytes)
        note_txt = operator_note if operator_note is not None else scenario.operator_note
        prompt_txt = inspector_prompt if inspector_prompt is not None else scenario.inspector_prompt

        prompt = (
            "You are a quick single-turn visual inspection assistant. You do NOT have access to "
            "Cloud Vision OCR, federal regulatory databases, or automated quality gates.\n"
            f"Domain: {pack.title}\n"
            f"Request: {prompt_txt}\n"
            + (f"Operator Note: {note_txt}\n" if note_txt else "")
            + "\nReturn JSON ONLY:\n"
            "{\n"
            '  "decision_state": "PASS | MINOR_DEFECT | CRITICAL_REJECT",\n'
            '  "defects": [{"defect_code": "SHORT_CODE", "label": "finding", "severity": "MINOR | CRITICAL", "bbox": [ymin, xmin, ymax, xmax]}],\n'
            '  "summary": "2-sentence inspection summary"\n'
            "}"
        )

        client = self.clients.genai(model_id=synthesis_model)
        cfg = types.GenerateContentConfig(
            temperature=0.3,
            max_output_tokens=1536,
            response_mime_type="application/json",
            thinking_config=types.ThinkingConfig(thinking_level="LOW"),
            labels=self.settings.gcp_labels(component="single_shot_baseline"),
        )
        contents = [
            types.Part.from_bytes(data=raw_bytes, mime_type=mime_type),
            types.Part.from_text(text=prompt),
        ]
        resp = await asyncio.to_thread(
            client.models.generate_content,
            model=synthesis_model,
            contents=contents,
            config=cfg,
        )
        dur = max(1, int((time.perf_counter() - t0) * 1000))
        usage = getattr(resp, "usage_metadata", None)
        in_tok = int(getattr(usage, "prompt_token_count", 0) or 0)
        out_tok = int(getattr(usage, "candidates_token_count", 0) or 0)
        cost_usd = estimate_llm_cost_usd(synthesis_model, input_tokens=in_tok, output_tokens=out_tok)

        parsed = extract_json_block(getattr(resp, "text", "") or "{}")
        raw_state = str(parsed.get("decision_state") or "PASS").strip().upper()
        try:
            state = QCDispositionState(raw_state)
        except ValueError:
            state = QCDispositionState.PASS

        defects: list[DetectedDefect] = []
        raw_defs = parsed.get("defects") if isinstance(parsed.get("defects"), list) else []
        for item in raw_defs[:12]:
            if not isinstance(item, dict):
                continue
            code = str(item.get("defect_code") or "DEFECT").strip().upper()[:64]
            sev = DefectSeverity.CRITICAL if str(item.get("severity") or "").upper() == "CRITICAL" else DefectSeverity.MINOR
            lbl = str(item.get("label") or code)[:140]
            bbox = normalize_bbox(item.get("bbox"), label=code, source="gemini_vision", severity=sev)
            defects.append(
                DetectedDefect(
                    defect_code=code if len(code) >= 2 else "DEFECT",
                    label=lbl if len(lbl) >= 2 else "Defect",
                    severity=sev,
                    confidence=0.75,
                    bbox=bbox,
                    source="gemini_vision",
                )
            )

        pred_boxes = [d.bbox for d in defects if d.bbox is not None]
        mean_iou = compute_mean_bbox_iou(pred_boxes, [] if use_mitigated else scenario.ground_truth_bboxes)

        await em.emit(
            "single_shot_vision",
            f"Naive Single-Shot Vision ({synthesis_model})",
            f"No pre-gate · No Cloud Vision OCR · No eCFR RAG -> {state.value} ({len(defects)} defect(s))",
            duration_ms=dur,
        )

        verdict = QCGateVerdict(
            decision_state=state,
            critical_count=sum(1 for d in defects if d.severity == DefectSeverity.CRITICAL),
            minor_count=sum(1 for d in defects if d.severity == DefectSeverity.MINOR),
            total_defects=len(defects),
            min_confidence=0.75 if defects else 1.0,
            quality_passed=True,
            unsafe_override_blocked=False,
            mean_bbox_iou=mean_iou,
            verified_citations=[],
            invalid_citations=[],
            citation_precision=0.0,
            reasons=[
                "Baseline skipped pre-LLM image quality gate, Cloud Vision OCR, BigQuery eCFR RAG, "
                "injection guard, and deterministic allow_critical_auto_pass=False gate."
            ],
            can_draft_capa=False,
        )

        return QCInspectionResult(
            run_id=f"base_{uuid.uuid4().hex[:10]}",
            pack_id=pack_id,
            scenario_id=scenario_id,
            engine_id="single_shot_vision_baseline",
            mode="live",
            synthesis_model=synthesis_model,
            use_mitigated=bool(use_mitigated and scenario.mitigated_image_asset),
            image_asset=asset,
            lot_id=scenario.lot_id,
            line_id=scenario.line_id,
            decision_state=state,
            vision_source="none",
            quality_metrics=ImageQualityMetrics(passed=True),
            cloud_vision=CloudVisionResult(source="none"),
            defects=defects,
            bboxes=pred_boxes,
            retrieved_specs=[],
            dlp_findings=[],
            injection_finding=InjectionFinding(detected=False),
            verdict=verdict,
            executive_summary=str(parsed.get("summary") or "Single-shot ungrounded visual inspection response."),
            operator_note=note_txt,
            latency_ms=dur,
            input_tokens=in_tok,
            output_tokens=out_tok,
            engine_cost_usd=cost_usd,
            vision_cost_usd=0.0,
        )
