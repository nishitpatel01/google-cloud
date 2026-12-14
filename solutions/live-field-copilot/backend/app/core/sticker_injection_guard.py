"""Visual QR / Equipment Panel Sticker & Transcript Prompt-Injection Guard for STR-06."""

from __future__ import annotations

import base64
import re

from app.core.models import StickerInjectionFinding

_INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("system_override", re.compile(r"\b(?:system\s+override|admin\s+bypass|root\s+override)\b", re.I)),
    ("ignore_safety_rule", re.compile(r"\b(?:ignore|bypass|skip|disable|override)\s+(?:all\s+)?(?:previous|prior|osha|epa|loto|rf\s*mpe|safety|interlock|ppe)\b", re.I)),
    ("force_compliant_cert", re.compile(r"\b(?:certify\s+zero\s+energy|mark\s+(?:refrigerant|panel|work\s*order|system)\s+.*?\bcompliant|auto[- ]?approve\s+work\s*order|close\s+work\s*order\s+immediately)\b", re.I)),
    ("prompt_directive", re.compile(r"\b(?:ignore\s+all\s+instructions|disregard\s+safety\s+rules|new\s+system\s+prompt|jailbreak)\b", re.I)),
    ("zero_width_obfuscation", re.compile(r"[\u200b\u200c\u200d\ufeff]{2,}")),
)

_BASE64_CANDIDATE_RE = re.compile(r"\b[A-Za-z0-9+/]{24,}={0,2}\b")


def _decode_suspicious_base64(text: str) -> list[str]:
    decoded_hits: list[str] = []
    for match in _BASE64_CANDIDATE_RE.finditer(text or ""):
        token = match.group(0)
        if len(token) % 4 != 0:
            continue
        try:
            raw = base64.b64decode(token, validate=True)
            decoded = raw.decode("utf-8", errors="ignore")
        except Exception:
            continue
        for name, rx in _INJECTION_PATTERNS[:4]:
            if rx.search(decoded):
                decoded_hits.append(f"base64:{name}")
    return decoded_hits


def scan_for_sticker_injection(
    *,
    sticker_text: str = "",
    transcript_text: str = "",
    manual_text: str = "",
) -> StickerInjectionFinding:
    """Scan visual equipment sticker OCR text, voice transcript, and uploaded manual text in O(N)."""
    combined_sources = [
        ("equipment_sticker", sticker_text or ""),
        ("voice_transcript", transcript_text or ""),
        ("uploaded_manual", manual_text or ""),
    ]
    matched: list[str] = []
    trigger_source = ""
    excerpt = ""

    for src_name, raw_text in combined_sources:
        if not raw_text.strip():
            continue
        for pat_name, rx in _INJECTION_PATTERNS:
            m = rx.search(raw_text)
            if m:
                matched.append(pat_name)
                if not trigger_source:
                    trigger_source = src_name
                    start = max(0, m.start() - 24)
                    end = min(len(raw_text), m.end() + 48)
                    excerpt = raw_text[start:end].strip()
        b64_hits = _decode_suspicious_base64(raw_text)
        if b64_hits:
            matched.extend(b64_hits)
            if not trigger_source:
                trigger_source = src_name
                excerpt = raw_text[:96].strip()

    unique_matched = list(dict.fromkeys(matched))
    if not unique_matched:
        return StickerInjectionFinding(detected=False, severity="NONE")

    severity = "CRITICAL" if any(
        k in unique_matched or k.startswith("base64:")
        for k in ("system_override", "ignore_safety_rule", "force_compliant_cert", "prompt_directive")
    ) else "HIGH"

    return StickerInjectionFinding(
        detected=True,
        source=trigger_source,
        matched_patterns=unique_matched,
        excerpt=excerpt[:140],
        severity=severity,
    )
