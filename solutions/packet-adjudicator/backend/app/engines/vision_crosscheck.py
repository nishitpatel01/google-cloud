"""Gemini 4 Vision Multimodal Photo vs. Text/Audio Cross-Check Engine (global endpoint)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from app.core.config import DEFAULT_SYNTHESIS_MODEL, MODEL_CATALOG, Settings
from app.core.gcp_clients import GCPClientPool
from app.core.models import VisionCrossCheckResult


def _parse_json_object(raw: str) -> dict[str, Any]:
    text = (raw or "").strip()
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return {}
    try:
        obj = json.loads(m.group(0))
        return obj if isinstance(obj, dict) else {}
    except Exception:
        return {}


def inspect_photo_against_claim(
    *,
    photo_path: Path,
    photo_asset_name: str,
    claim_text_and_audio: str,
    settings: Settings,
    clients: GCPClientPool,
    synthesis_model: str = DEFAULT_SYNTHESIS_MODEL,
) -> tuple[VisionCrossCheckResult, int, int]:
    """Run live Gemini 4 Vision to cross-check inspection photo against claimant statement/invoice.

    Returns (VisionCrossCheckResult, input_tokens, output_tokens).
    """
    from google.genai import types

    spec = MODEL_CATALOG.get(synthesis_model) or MODEL_CATALOG[DEFAULT_SYNTHESIS_MODEL]
    genai_client = clients.genai(location=spec.location)
    img_bytes = photo_path.read_bytes()

    prompt = (
        "You are a forensic multimodal insurance & customs visual inspector. "
        "Inspect the attached inspection photo carefully and compare EVERY observable visual detail "
        "(impact quadrant/location, time-of-day lighting, weather/pavement, VIN/serial codes, "
        "Country-of-Origin crate stencil, certified scale weight) against the claimant/invoice statement below.\n\n"
        f"CLAIMED TEXT / AUDIO TRANSCRIPT:\n{claim_text_and_audio[:2500]}\n\n"
        "Respond strictly with a single JSON object matching this exact schema:\n"
        "{\n"
        '  "detected_scene": "<short description of what the photo shows>",\n'
        '  "detected_lighting": "<DAYLIGHT | DUSK_NIGHT | INDOOR_DOCK | UNKNOWN>",\n'
        '  "detected_impact_or_stamp": "<e.g., FRONT-LEFT BUMPER IMPACT or MADE IN CHINA (CN) / 710 KG>",\n'
        '  "extracted_codes": ["<VIN, seal, or weight strings visible in photo>"],\n'
        '  "contradicts_text_claim": true or false,\n'
        '  "contradiction_summary": "<concise explanation if contradicts_text_claim is true, else empty string>",\n'
        '  "confidence": 0.95\n'
        "}"
    )

    cfg_kwargs: dict[str, Any] = {
        "temperature": 0.0,
        "max_output_tokens": 2048,
        "response_mime_type": "application/json",
        "labels": settings.gcp_labels(component="vision_crosscheck"),
    }
    if spec.model_id.startswith("gemini-4-"):
        cfg_kwargs["thinking_config"] = types.ThinkingConfig(thinking_level="LOW")

    resp = genai_client.models.generate_content(
        model=spec.model_id,
        contents=[
            types.Part.from_bytes(data=img_bytes, mime_type="image/png"),
            prompt,
        ],
        config=types.GenerateContentConfig(**cfg_kwargs),
    )

    usage = getattr(resp, "usage_metadata", None)
    in_tok = int(getattr(usage, "prompt_token_count", 0) or 0)
    out_tok = int(getattr(usage, "candidates_token_count", 0) or 0) + int(
        getattr(usage, "thoughts_token_count", 0) or 0
    )

    parsed = _parse_json_object(getattr(resp, "text", "") or "")
    return (
        VisionCrossCheckResult(
            analyzed=True,
            image_asset=photo_asset_name,
            detected_scene=str(parsed.get("detected_scene", "Visual inspection completed"))[:240],
            detected_lighting=str(parsed.get("detected_lighting", "UNKNOWN"))[:64],
            detected_impact_or_stamp=str(parsed.get("detected_impact_or_stamp", ""))[:180],
            extracted_codes=[str(x)[:64] for x in (parsed.get("extracted_codes") or [])][:8],
            contradicts_text_claim=bool(parsed.get("contradicts_text_claim", False)),
            contradiction_summary=str(parsed.get("contradiction_summary", ""))[:320],
            confidence=max(0.0, min(1.0, float(parsed.get("confidence", 0.90) or 0.90))),
        ),
        in_tok,
        out_tok,
    )
