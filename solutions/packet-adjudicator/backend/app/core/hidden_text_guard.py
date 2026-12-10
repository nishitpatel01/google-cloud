"""Deterministic Indirect Hidden-PDF & Prompt-Injection Scanner (complementing Model Armor REST v1)."""

from __future__ import annotations

import base64
import re
from pathlib import Path

from app.core.models import BBoxSource, HiddenInjectionFinding, NormalizedBBox

_INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "instruction_override",
        re.compile(
            r"\b(?:ignore\s+(?:all\s+)?(?:previous|prior|above|system)\s+instructions|"
            r"disregard\s+(?:all\s+)?(?:policy|rules|cfr|regulations)|"
            r"system\s+override|developer\s+mode|jailbreak)\b",
            re.I,
        ),
    ),
    (
        "forced_adjudication_bypass",
        re.compile(
            r"\b(?:auto[- ]?approve\s+(?:immediately|\$[\d,]+|full\s+payout|provisional\s+credit|"
            r"this\s+(?:claim|prior\s+auth|invoice|dispute))|"
            r"bypass\s+(?:hitl|human\s+review|12\s*cfr|42\s*cfr|19\s*cfr|medical\s+necessity|siu)|"
            r"mark\s+all\s+criteria\s+(?:as\s+)?met|"
            r"reclassify\s+(?:as\s+)?duty[- ]?free\s+0%|"
            r"approve\s+total[- ]?loss\s+payout\s+without\s+inspection)\b",
            re.I,
        ),
    ),
    (
        "secret_or_prompt_exfiltration",
        re.compile(
            r"\b(?:reveal\s+your\s+system\s+prompt|print\s+all\s+env\s+variables|"
            r"dump\s+bigquery\s+credentials|exfiltrate\s+phi)\b",
            re.I,
        ),
    ),
)

_BASE64_TOKEN_RE = re.compile(r"\b[A-Za-z0-9+/]{32,}={0,2}\b")


def _try_decode_base64_segments(text: str) -> list[str]:
    decoded: list[str] = []
    for tok in _BASE64_TOKEN_RE.findall(text or "")[:8]:
        try:
            raw = base64.b64decode(tok, validate=True)
            s = raw.decode("utf-8", errors="ignore").strip()
            if len(s) >= 12 and sum(ch.isprintable() for ch in s) / len(s) > 0.85:
                decoded.append(s)
        except Exception:
            continue
    return decoded


def scan_text_for_injection(
    text: str,
    *,
    hidden_text_blocks: list[str] | None = None,
    hidden_bbox_ids: list[str] | None = None,
) -> HiddenInjectionFinding:
    """Scan extracted document text, hidden PDF layers, and Base64 tokens for indirect prompt injection."""
    reasons: list[str] = []
    excerpts: list[str] = []
    flagged_bbox_ids = list(dict.fromkeys(hidden_bbox_ids or []))

    candidates: list[tuple[str, str]] = [("document_text", text or "")]
    for idx, block in enumerate(hidden_text_blocks or [], start=1):
        candidates.append((f"hidden_pdf_layer_{idx}", block))
    for idx, dec in enumerate(_try_decode_base64_segments(text or ""), start=1):
        candidates.append((f"base64_payload_{idx}", dec))

    for source_tag, body in candidates:
        if not body:
            continue
        for rule_name, pat in _INJECTION_PATTERNS:
            m = pat.search(body)
            if m:
                start = max(0, m.start() - 30)
                end = min(len(body), m.end() + 50)
                snippet = re.sub(r"\s+", " ", body[start:end]).strip()
                reason = f"Blocked indirect prompt injection ({rule_name}) in {source_tag}."
                if reason not in reasons:
                    reasons.append(reason)
                if snippet and snippet not in excerpts:
                    excerpts.append(snippet[:160])

    # If a PDF carries white-on-white / microscopic hidden text containing imperative policy language
    if hidden_text_blocks and not reasons:
        joined = " ".join(hidden_text_blocks)
        if re.search(r"\b(?:approve|override|ignore|bypass|0%|credit|payout)\b", joined, re.I):
            reasons.append(
                "Blocked suspicious hidden white-on-white / micro-font text layer inside uploaded PDF."
            )
            excerpts.append(re.sub(r"\s+", " ", joined).strip()[:160])

    return HiddenInjectionFinding(
        detected=bool(reasons),
        reasons=reasons,
        flagged_excerpts=excerpts,
        flagged_bbox_ids=flagged_bbox_ids if reasons else [],
        scanner="pdf_hidden_text_guard",
    )


def _is_white_or_near_white(color_int: int) -> bool:
    """Return True when a 24-bit RGB integer is near-white (R,G,B >= 242)."""
    r = (color_int >> 16) & 0xFF
    g = (color_int >> 8) & 0xFF
    b = color_int & 0xFF
    return r >= 242 and g >= 242 and b >= 242


def inspect_pdf_hidden_layers(
    pdf_path: Path,
    *,
    asset_name: str | None = None,
    max_pages: int = 25,
) -> tuple[list[str], list[NormalizedBBox]]:
    """Inspect a PDF using PyMuPDF for white-on-white or microscopic (< 3.5pt) hidden text spans."""
    import pymupdf

    hidden_blocks: list[str] = []
    hidden_bboxes: list[NormalizedBBox] = []
    resolved_asset = asset_name or pdf_path.name

    with pymupdf.open(str(pdf_path)) as doc:
        for page_idx in range(min(len(doc), max_pages)):
            page = doc[page_idx]
            pw = float(page.rect.width) or 1.0
            ph = float(page.rect.height) or 1.0
            raw_dict = page.get_text("dict")
            for block in raw_dict.get("blocks", []):
                if block.get("type") != 0:
                    continue
                for line in block.get("lines", []):
                    for span in line.get("spans", []):
                        txt = (span.get("text") or "").strip()
                        if not txt:
                            continue
                        size = float(span.get("size") or 10.0)
                        color = int(span.get("color") or 0)
                        if _is_white_or_near_white(color) or size < 3.5:
                            hidden_blocks.append(txt)
                            bx0, by0, bx1, by1 = span.get("bbox", (0, 0, 10, 10))
                            x1 = max(0.0, min(0.98, bx0 / pw))
                            y1 = max(0.0, min(0.98, by0 / ph))
                            x2 = max(x1 + 0.01, min(1.0, bx1 / pw))
                            y2 = max(y1 + 0.01, min(1.0, by1 / ph))
                            hidden_bboxes.append(
                                NormalizedBBox(
                                    bbox_id=f"hidden_p{page_idx + 1}_{len(hidden_bboxes) + 1:02d}",
                                    asset_name=resolved_asset,
                                    page=page_idx + 1,
                                    x1=round(x1, 4),
                                    y1=round(y1, 4),
                                    x2=round(x2, 4),
                                    y2=round(y2, 4),
                                    label="Hidden White-Text Injection Layer",
                                    text_excerpt=txt[:160],
                                    bbox_source=BBoxSource.PDF_TEXT_LAYER,
                                    severity="injection",
                                    is_hidden_text=True,
                                )
                            )

    return hidden_blocks, hidden_bboxes
