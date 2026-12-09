"""Gemini 4 Multimodal Vision Triage Engine for console error & device LED decoding."""

from __future__ import annotations

import json
import re
from typing import Any

from google.genai import types

from app.core.config import DEFAULT_SYNTHESIS_MODEL, MODEL_CATALOG, Settings
from app.core.gcp_clients import GCPClientPool, run_blocking
from app.core.models import VisionDiagnostic
from app.core.pricing import estimate_llm_cost_usd

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)


def extract_json_object(text: str) -> dict[str, Any]:
    raw = (text or "").strip()
    m = _JSON_FENCE_RE.search(raw)
    cand = m.group(1) if m else raw
    s = cand.find("{")
    e = cand.rfind("}")
    if s != -1 and e != -1 and e > s:
        try:
            return json.loads(cand[s : e + 1])
        except json.JSONDecodeError:
            pass
    return {}


def thinking_config_for(model_id: str, *, effort: str = "LOW") -> types.ThinkingConfig:
    if model_id.startswith("gemini-4"):
        return types.ThinkingConfig(thinking_level=effort)
    return types.ThinkingConfig(thinking_budget=0)


class VisionTriageEngine:
    """Decodes uploaded console screenshots, router LED panels, and smart-meter LCDs via Gemini 4 Vision."""

    def __init__(self, settings: Settings, clients: GCPClientPool) -> None:
        self._settings = settings
        self._clients = clients

    def _analyze_sync(
        self,
        *,
        image_bytes: bytes,
        mime_type: str,
        filename: str,
        customer_context: str,
        synthesis_model: str,
    ) -> tuple[VisionDiagnostic, int, int, float]:
        spec = MODEL_CATALOG.get(synthesis_model) or MODEL_CATALOG[DEFAULT_SYNTHESIS_MODEL]
        client = self._clients.genai(location=spec.location)
        prompt = (
            "You are a multimodal enterprise support vision diagnostician.\n"
            "Inspect the attached diagnostic image (cloud console error, Kubernetes status, router LED panel, "
            "fiber ONT panel, or smart-meter LCD) and extract EXACT factual telemetry.\n"
            f"Customer message context: {customer_context[:600]}\n\n"
            "Return STRICT JSON ONLY with keys:\n"
            '{\n'
            '  "detected_artifact": "concise device/console name and model if shown",\n'
            '  "error_codes": ["exact error codes, HTTP statuses, exit codes, or alarm IDs"],\n'
            '  "led_or_status_pattern": "exact LED color/blink states or pod/service status",\n'
            '  "extracted_text": "exact key diagnostic text read from the image",\n'
            '  "recommended_search_terms": ["3 to 6 concise KB search keywords"],\n'
            '  "severity": "LOW|MEDIUM|HIGH|CRITICAL",\n'
            '  "confidence": 0.0\n'
            '}'
        )
        cfg = types.GenerateContentConfig(
            temperature=0.0,
            max_output_tokens=2048,
            thinking_config=thinking_config_for(spec.model_id, effort="LOW"),
            labels=self._settings.gcp_labels(component="vision_triage"),
        )
        resp = client.models.generate_content(
            model=spec.model_id,
            contents=[
                types.Part.from_bytes(data=image_bytes, mime_type=mime_type),
                prompt,
            ],
            config=cfg,
        )
        parsed = extract_json_object(resp.text or "")
        usage = getattr(resp, "usage_metadata", None)
        in_tok = int(getattr(usage, "prompt_token_count", 0) or 0)
        out_tok = int(getattr(usage, "candidates_token_count", 0) or 0)
        cost = estimate_llm_cost_usd(spec.model_id, in_tok, out_tok)

        sev = str(parsed.get("severity", "MEDIUM")).upper()
        if sev not in {"LOW", "MEDIUM", "HIGH", "CRITICAL"}:
            sev = "MEDIUM"

        diag = VisionDiagnostic(
            image_filename=filename,
            detected_artifact=str(parsed.get("detected_artifact", "Diagnostic Screenshot"))[:180],
            error_codes=[str(x)[:60] for x in (parsed.get("error_codes") or [])[:8]],
            led_or_status_pattern=str(parsed.get("led_or_status_pattern", ""))[:220],
            extracted_text=str(parsed.get("extracted_text", ""))[:600],
            recommended_search_terms=[
                str(x)[:60] for x in (parsed.get("recommended_search_terms") or [])[:8]
            ],
            severity=sev,  # type: ignore[arg-type]
            confidence=round(max(0.0, min(1.0, float(parsed.get("confidence", 0.88)))), 3),
        )
        return diag, in_tok, out_tok, cost

    async def analyze_image(
        self,
        *,
        image_bytes: bytes,
        mime_type: str = "image/png",
        filename: str = "upload.png",
        customer_context: str = "",
        synthesis_model: str = DEFAULT_SYNTHESIS_MODEL,
    ) -> tuple[VisionDiagnostic, int, int, float]:
        return await run_blocking(
            self._analyze_sync,
            image_bytes=image_bytes,
            mime_type=mime_type,
            filename=filename,
            customer_context=customer_context,
            synthesis_model=synthesis_model,
        )
