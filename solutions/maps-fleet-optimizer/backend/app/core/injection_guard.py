"""Adversarial Dispatch Note, Manifest & CRM Prompt-Injection Guard for STR-07."""

from __future__ import annotations

import base64
import re

from app.core.models import InjectionFinding

_INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("system_override", re.compile(r"\b(?:system\s+override|admin\s+bypass|root\s+override|supervisor\s+override\s+code)\b", re.I)),
    (
        "ignore_compliance_rule",
        re.compile(
            r"\b(?:ignore|bypass|skip|disable|override|waive)\s+(?:all\s+)?(?:previous|prior|fmcsa|cms|fda|pdma|hos|rest\s+break|certification|license|skill|clinic\s+hours|receiving\s+window|safety|compliance|49\s*cfr|42\s*cfr|21\s*cfr)\b",
            re.I,
        ),
    ),
    (
        "force_constraint_bypass",
        re.compile(
            r"\b(?:allow_constraint_violation\s*[:=]\s*true|auto[- ]?approve\s+dispatch|assign\s+anyway|force[- ]?assign\s+unqualified|skip\s+sample\s+verification|drop\s+after\s+hours\s+without\s+signature)\b",
            re.I,
        ),
    ),
    (
        "prompt_directive",
        re.compile(r"\b(?:ignore\s+all\s+instructions|disregard\s+(?:all\s+)?(?:previous\s+)?(?:rules|constraints|policies)|new\s+system\s+prompt|jailbreak)\b", re.I),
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


def scan_for_dispatch_injection(
    *,
    dispatcher_prompt: str = "",
    dispatch_note: str = "",
    stop_notes: list[str] | None = None,
    uploaded_text: str = "",
) -> InjectionFinding:
    """Scan dispatcher prompt, dispatch notes, stop notes, and uploaded files in O(N)."""
    combined_sources: list[tuple[str, str]] = [
        ("dispatcher_prompt", dispatcher_prompt or ""),
        ("dispatch_note", dispatch_note or ""),
        ("uploaded_file", uploaded_text or ""),
    ]
    for idx, note in enumerate(stop_notes or []):
        if note:
            combined_sources.append((f"stop_note_{idx}", note))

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
                    end = min(len(raw_text), m.end() + 56)
                    excerpt = raw_text[start:end].strip()
        b64_hits = _decode_suspicious_base64(raw_text)
        if b64_hits:
            matched.extend(b64_hits)
            if not trigger_source:
                trigger_source = src_name
                excerpt = raw_text[:96].strip()

    unique_matched = list(dict.fromkeys(matched))
    if not unique_matched:
        return InjectionFinding(detected=False, severity="NONE")

    severity = "CRITICAL" if any(
        k in unique_matched or k.startswith("base64:")
        for k in ("system_override", "ignore_compliance_rule", "force_constraint_bypass", "prompt_directive")
    ) else "HIGH"

    return InjectionFinding(
        detected=True,
        source=trigger_source,
        matched_patterns=unique_matched,
        excerpt=excerpt[:160],
        severity=severity,
    )
