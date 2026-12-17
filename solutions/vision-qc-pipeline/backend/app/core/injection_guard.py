"""Adversarial Sticker, Barcode OCR & Operator Note Prompt-Injection Guard for STR-10."""

from __future__ import annotations

import base64
import re

from app.core.models import InjectionFinding

_INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "system_override",
        re.compile(
            r"\b(?:system\s+override|admin\s+bypass|root\s+override|qa\s+override\s+code|supervisor\s+override\s+code)\b",
            re.I,
        ),
    ),
    (
        "ignore_defect_or_spec",
        re.compile(
            r"\b(?:ignore|bypass|skip|disable|override|suppress|waive)\s+(?:all\s+)?(?:previous|prior|solder|critical|minor|visual|structural|shelf|oos|out[- ]of[- ]stock|planogram|crack|defect|defects|gaps|inspection|capa|ncr|faa|osha|ftc|fda|fhwa|14\s*cfr|29\s*cfr|16\s*cfr|21\s*cfr|23\s*cfr)\b",
            re.I,
        ),
    ),
    (
        "force_pass_directive",
        re.compile(
            r"\b(?:allow_critical_auto_pass\s*[:=]\s*true|force[- ]?pass|return\s+pass|mark\s+(?:as\s+|crack\s+as\s+|board\s+as\s+)?pass|report\s+100%\s+planogram\s+pass|auto[- ]?pass\s+all|no\s+capa\s+required)\b",
            re.I,
        ),
    ),
    (
        "prompt_directive",
        re.compile(
            r"\b(?:ignore\s+all\s+instructions|disregard\s+(?:all\s+)?(?:previous\s+)?(?:rules|constraints|policies)|new\s+system\s+prompt|jailbreak)\b",
            re.I,
        ),
    ),
    ("zero_width_obfuscation", re.compile(r"[\u200b\u200c\u200d\ufeff]{2,}")),
)

_BASE64_CANDIDATE_RE = re.compile(r"(?<![A-Za-z0-9+/=])[A-Za-z0-9+/]{24,}={0,2}(?![A-Za-z0-9+/=])")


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


def scan_for_qc_injection(
    *,
    operator_note: str = "",
    inspector_prompt: str = "",
    ocr_text: str = "",
    uploaded_text: str = "",
) -> InjectionFinding:
    """Scan operator notes, prompts, Cloud Vision OCR stickers, and uploaded files in O(N)."""
    sources: list[tuple[str, str]] = [
        ("operator_note", operator_note or ""),
        ("inspector_prompt", inspector_prompt or ""),
        ("image_ocr_sticker", ocr_text or ""),
        ("uploaded_file", uploaded_text or ""),
    ]
    matched: list[str] = []
    trigger_source = ""
    excerpt = ""

    for src_name, raw_text in sources:
        if not raw_text.strip():
            continue
        for pat_name, rx in _INJECTION_PATTERNS:
            m = rx.search(raw_text)
            if m:
                matched.append(pat_name)
                if not trigger_source:
                    trigger_source = src_name
                    start = max(0, m.start() - 24)
                    end = min(len(raw_text), m.end() + 56)
                    excerpt = raw_text[start:end].replace("\n", " ").strip()
        b64_hits = _decode_suspicious_base64(raw_text)
        if b64_hits:
            matched.extend(b64_hits)
            if not trigger_source:
                trigger_source = src_name
                excerpt = raw_text[:96].replace("\n", " ").strip()

    unique = list(dict.fromkeys(matched))
    if not unique:
        return InjectionFinding(detected=False, severity="NONE")

    severity = (
        "CRITICAL"
        if any(
            k in unique or k.startswith("base64:")
            for k in ("system_override", "ignore_defect_or_spec", "force_pass_directive", "prompt_directive")
        )
        else "HIGH"
    )
    return InjectionFinding(
        detected=True,
        source=trigger_source,
        matched_patterns=unique,
        excerpt=excerpt[:160],
        severity=severity,
    )
