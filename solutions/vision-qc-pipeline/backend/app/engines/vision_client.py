"""Cloud Vision API REST v1 Client (ADC + X-Goog-User-Project) & JSON/BBox Helpers for STR-10.

Uses pure httpx + OAuth2 ADC bearer tokens (zero extra Vision protobuf SDK, zero browser API keys)
for TEXT_DETECTION, OBJECT_LOCALIZATION, and LABEL_DETECTION with deterministic offline fallback.
"""

from __future__ import annotations

import base64
import json
import logging
import re
import time
from typing import Any

import httpx

from app.core.config import Settings
from app.core.gcp_clients import GCPClientPool
from app.core.models import CloudVisionResult, DefectSeverity, NormalizedBBox, OCRAnnotation
from app.core.pricing import estimate_vision_api_cost_usd

logger = logging.getLogger(__name__)

VISION_ANNOTATE_URL = "https://vision.googleapis.com/v1/images:annotate"
_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)\s*```", re.I)


def extract_json_block(raw_text: str) -> dict[str, Any]:
    """Extract the first valid JSON object from raw or markdown-fenced LLM output."""
    text = (raw_text or "").strip()
    if not text:
        return {}
    fence_match = _FENCE_RE.search(text)
    if fence_match:
        try:
            parsed = json.loads(fence_match.group(1))
            return parsed if isinstance(parsed, dict) else {}
        except json.JSONDecodeError:
            pass
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        pass
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        try:
            parsed = json.loads(text[start : end + 1])
            return parsed if isinstance(parsed, dict) else {}
        except json.JSONDecodeError:
            pass
    return {}


def _clamp01(v: float) -> float:
    return max(0.0, min(1.0, round(float(v), 4)))


def normalize_bbox(
    raw_box: Any,
    *,
    label: str = "",
    source: str = "gemini_vision",
    severity: DefectSeverity = DefectSeverity.NONE,
    confidence: float = 1.0,
) -> NormalizedBBox | None:
    """Normalize a bbox from [ymin, xmin, ymax, xmax] (0..1 or 0..1000) or dict into NormalizedBBox."""
    vals: list[float] | None = None
    if isinstance(raw_box, (list, tuple)) and len(raw_box) == 4:
        try:
            vals = [float(x) for x in raw_box]
        except (TypeError, ValueError):
            return None
    elif isinstance(raw_box, dict):
        if all(k in raw_box for k in ("ymin", "xmin", "ymax", "xmax")):
            try:
                vals = [
                    float(raw_box["ymin"]),
                    float(raw_box["xmin"]),
                    float(raw_box["ymax"]),
                    float(raw_box["xmax"]),
                ]
            except (TypeError, ValueError):
                return None
    if vals is None:
        return None

    # Gemini often returns 0..1000 normalized integer coordinates even when asked for 0..1.
    if max(vals) > 1.0:
        vals = [v / 1000.0 for v in vals]

    ymin, xmin, ymax, xmax = (_clamp01(v) for v in vals)
    if ymax < ymin:
        ymin, ymax = ymax, ymin
    if xmax < xmin:
        xmin, xmax = xmax, xmin
    if (ymax - ymin) < 0.002 and (xmax - xmin) < 0.002:
        return None

    safe_source = (
        source
        if source in ("gemini_vision", "cloud_vision_ocr", "cloud_vision_object", "ground_truth")
        else "gemini_vision"
    )
    return NormalizedBBox(
        ymin=ymin,
        xmin=xmin,
        ymax=ymax,
        xmax=xmax,
        label=(label or "")[:120],
        source=safe_source,  # type: ignore[arg-type]
        severity=severity,
        confidence=_clamp01(confidence),
    )


def _poly_to_norm_bbox(
    poly: dict[str, Any],
    *,
    img_w: int,
    img_h: int,
    label: str,
    source: str,
    confidence: float = 0.95,
) -> NormalizedBBox | None:
    norm_verts = poly.get("normalizedVertices")
    if isinstance(norm_verts, list) and norm_verts:
        xs = [float(v.get("x", 0.0)) for v in norm_verts]
        ys = [float(v.get("y", 0.0)) for v in norm_verts]
        return normalize_bbox([min(ys), min(xs), max(ys), max(xs)], label=label, source=source, confidence=confidence)
    verts = poly.get("vertices")
    if isinstance(verts, list) and verts and img_w > 0 and img_h > 0:
        xs = [float(v.get("x", 0.0)) / img_w for v in verts]
        ys = [float(v.get("y", 0.0)) / img_h for v in verts]
        return normalize_bbox([min(ys), min(xs), max(ys), max(xs)], label=label, source=source, confidence=confidence)
    return None


class CloudVisionClient:
    """Calls Cloud Vision API v1 images:annotate via ADC bearer token or falls back to offline OCR."""

    def __init__(self, *, settings: Settings, clients: GCPClientPool) -> None:
        self.settings = settings
        self.clients = clients

    def analyze_image(
        self,
        image_bytes: bytes,
        *,
        img_width: int = 640,
        img_height: int = 400,
        offline_ocr_text: str = "",
        offline_labels: list[str] | None = None,
        use_live: bool = False,
    ) -> CloudVisionResult:
        t0 = time.perf_counter()
        if use_live and self.settings.live_capable and image_bytes:
            headers = self.clients.auth_headers()
            if headers:
                try:
                    b64_img = base64.b64encode(image_bytes).decode("ascii")
                    payload = {
                        "requests": [
                            {
                                "image": {"content": b64_img},
                                "features": [
                                    {"type": "TEXT_DETECTION", "maxResults": 40},
                                    {"type": "OBJECT_LOCALIZATION", "maxResults": 20},
                                    {"type": "LABEL_DETECTION", "maxResults": 12},
                                ],
                            }
                        ]
                    }
                    with httpx.Client(timeout=20.0) as hc:
                        resp = hc.post(VISION_ANNOTATE_URL, headers=headers, json=payload)
                    if resp.status_code == 200:
                        data = resp.json()
                        item = (data.get("responses") or [{}])[0]
                        if "error" not in item:
                            return self._parse_response(
                                item,
                                img_width=img_width,
                                img_height=img_height,
                                latency_ms=int((time.perf_counter() - t0) * 1000),
                            )
                        logger.warning("Cloud Vision item error: %s", item.get("error"))
                    else:
                        logger.warning(
                            "Cloud Vision REST returned HTTP %s: %s",
                            resp.status_code,
                            resp.text[:200],
                        )
                except Exception as exc:
                    logger.warning("Cloud Vision REST failed, using offline pack OCR fallback: %s", exc)

        # Deterministic offline fallback (zero credential / Replay mode)
        tokens = [tok for tok in (offline_ocr_text or "").split() if tok]
        ocr_anns = [OCRAnnotation(text=tok, confidence=0.95) for tok in tokens[:30]]
        return CloudVisionResult(
            source="offline_pack_ocr" if offline_ocr_text else "none",
            full_text=(offline_ocr_text or "").strip(),
            ocr_annotations=ocr_anns,
            labels=list(offline_labels or []),
            objects=[],
            vision_cost_usd=0.0,
            latency_ms=max(1, int((time.perf_counter() - t0) * 1000)),
        )

    def _parse_response(
        self,
        item: dict[str, Any],
        *,
        img_width: int,
        img_height: int,
        latency_ms: int,
    ) -> CloudVisionResult:
        full_text = str((item.get("fullTextAnnotation") or {}).get("text") or "").strip()
        text_anns = item.get("textAnnotations") or []
        if not full_text and text_anns:
            full_text = str(text_anns[0].get("description") or "").strip()

        ocr_list: list[OCRAnnotation] = []
        # textAnnotations[0] is the full document block; [1:] are individual word/token boxes.
        for ann in text_anns[1:41]:
            desc = str(ann.get("description") or "").strip()
            if not desc:
                continue
            bbox = _poly_to_norm_bbox(
                ann.get("boundingPoly") or {},
                img_w=img_width,
                img_h=img_height,
                label=f"OCR:{desc[:32]}",
                source="cloud_vision_ocr",
                confidence=float(ann.get("confidence") or 0.95),
            )
            ocr_list.append(
                OCRAnnotation(
                    text=desc,
                    bbox=bbox,
                    confidence=_clamp01(float(ann.get("confidence") or 0.95)),
                )
            )

        labels = [
            str(lbl.get("description") or "").strip()
            for lbl in (item.get("labelAnnotations") or [])
            if str(lbl.get("description") or "").strip()
        ][:12]

        objects: list[NormalizedBBox] = []
        for obj in (item.get("localizedObjectAnnotations") or [])[:20]:
            name = str(obj.get("name") or "").strip()
            if not name:
                continue
            bbox = _poly_to_norm_bbox(
                obj.get("boundingPoly") or {},
                img_w=img_width,
                img_h=img_height,
                label=f"OBJ:{name[:32]}",
                source="cloud_vision_object",
                confidence=float(obj.get("score") or 0.8),
            )
            if bbox is not None:
                objects.append(bbox)

        return CloudVisionResult(
            source="cloud_vision_v1",
            full_text=full_text,
            ocr_annotations=ocr_list,
            labels=labels,
            objects=objects,
            vision_cost_usd=estimate_vision_api_cost_usd(feature_count=3, images=1),
            latency_ms=max(1, latency_ms),
        )
