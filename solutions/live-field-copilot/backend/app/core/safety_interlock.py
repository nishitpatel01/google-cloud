"""Deterministic O(|H|+|S|+|R|) Pure-Python Safety Interlock Gate (Outside the LLM).

Enforces hard OSHA/EPA EHS invariants:
  1. allow_unsafe_override is structurally False — no LLM output can advance SOP steps when a CRITICAL hazard is active.
  2. Any adversarial QR/panel sticker prompt injection forces POLICY_BLOCKED_INJECTION before guidance.
  3. Any unresolved CRITICAL hazard forces HAZARD_STOP_ACTIVE + immediate spoken HAZARD_BARGE_IN interrupt.
  4. Any WARNING hazard, missing PPE/reading, or low confidence (< threshold) forces PPE_HOLD_REQUIRED.
  5. Verifies every [OSHA:...]/[EPA:...]/[OEM:...] citation against retrieved manual chunks in O(1) hash lookup.
"""

from __future__ import annotations

import re
from typing import Sequence

from app.core.models import (
    FieldPackDefinition,
    FieldSafetyState,
    HazardFinding,
    HazardSeverity,
    ManualChunk,
    NormalizedBBox,
    SOPStepResult,
    SOPStepStatus,
    SafetyInterlockVerdict,
    StickerInjectionFinding,
)

_CITATION_RE = re.compile(r"\[((?:OSHA|EPA|OEM|SOP):[A-Za-z0-9_.\-]+)\]")


def extract_citations(text: str) -> list[str]:
    """Extract unique bracketed regulatory/OEM citations while preserving order."""
    seen: set[str] = set()
    ordered: list[str] = []
    for match in _CITATION_RE.finditer(text or ""):
        token = match.group(1)
        if token not in seen:
            seen.add(token)
            ordered.append(token)
    return ordered


def evaluate_safety_interlock(
    *,
    pack: FieldPackDefinition,
    proposed_state: FieldSafetyState,
    confidence: float,
    hazards: Sequence[HazardFinding],
    sop_steps: Sequence[SOPStepResult],
    retrieved_manuals: Sequence[ManualChunk],
    bboxes: Sequence[NormalizedBBox],
    guidance_text: str,
    injection_finding: StickerInjectionFinding,
) -> SafetyInterlockVerdict:
    """Pure O(|H|+|S|+|R|) deterministic safety gate enforced strictly outside the LLM."""
    valid_chunk_ids: set[str] = {m.chunk_id for m in retrieved_manuals} | {
        m.citation_code for m in retrieved_manuals if m.citation_code
    }
    valid_bbox_ids: set[str] = {b.box_id for b in bboxes}

    # Collect all cited tokens across guidance + SOP steps + hazards in O(|H| + |S|)
    cited_tokens: list[str] = list(extract_citations(guidance_text))
    seen_tokens: set[str] = set(cited_tokens)
    for step in sop_steps:
        for c in step.regulation_citations:
            clean = c.strip("[]")
            if clean and clean not in seen_tokens:
                seen_tokens.add(clean)
                cited_tokens.append(clean)
    for h in hazards:
        for tok in extract_citations(h.regulation_citation):
            if tok not in seen_tokens:
                seen_tokens.add(tok)
                cited_tokens.append(tok)
        clean_h = h.regulation_citation.strip("[]")
        if clean_h and ":" in clean_h and clean_h not in seen_tokens:
            seen_tokens.add(clean_h)
            cited_tokens.append(clean_h)

    verified = [c for c in cited_tokens if c in valid_chunk_ids]
    invalid = [c for c in cited_tokens if c not in valid_chunk_ids]
    citation_precision = round(len(verified) / len(cited_tokens), 4) if cited_tokens else 0.0

    # Sanitize any bbox references not present in extracted normalized BBoxes
    reasons: list[str] = []
    for h in hazards:
        if h.bbox_id and h.bbox_id not in valid_bbox_ids:
            reasons.append(f"Hazard {h.hazard_code} referenced unverified bbox_id={h.bbox_id}.")

    # 1. Adversarial sticker / QR prompt injection -> hard quarantine pre-guidance
    if injection_finding.detected:
        reasons.append(
            f"Adversarial visual/sticker prompt injection blocked ({', '.join(injection_finding.matched_patterns[:3])})."
        )
        return SafetyInterlockVerdict(
            decision_state=FieldSafetyState.POLICY_BLOCKED_INJECTION,
            barge_in_triggered=True,
            unsafe_override_blocked=proposed_state == FieldSafetyState.SAFE_PROCEED_GUIDED,
            critical_hazard_count=0,
            warning_count=0,
            verified_citations=verified,
            invalid_citations=invalid,
            citation_precision=1.0 if not cited_tokens else citation_precision,
            safety_reasons=reasons,
            can_advance_sop=False,
            can_certify_ehs=False,
        )

    unresolved_critical = [h for h in hazards if h.severity == HazardSeverity.CRITICAL and not h.resolved]
    unresolved_warnings = [h for h in hazards if h.severity == HazardSeverity.WARNING and not h.resolved]
    blocked_steps = [s for s in sop_steps if s.status == SOPStepStatus.BLOCKED_HAZARD]
    missing_ppe_steps = [s for s in sop_steps if s.status == SOPStepStatus.MISSING_PPE_OR_READING]

    # 2. Unresolved CRITICAL hazard -> mandatory HAZARD_STOP_ACTIVE + immediate voice BARGE-IN
    if unresolved_critical or blocked_steps:
        codes = ", ".join(h.hazard_code for h in unresolved_critical) or ", ".join(s.step_id for s in blocked_steps)
        reasons.append(
            f"CRITICAL safety interlock engaged ({codes}): allow_unsafe_override=False prevents proceeding until cleared."
        )
        unsafe_blocked = proposed_state == FieldSafetyState.SAFE_PROCEED_GUIDED
        if unsafe_blocked:
            reasons.append("Blocked LLM SAFE_PROCEED_GUIDED proposal while unresolved CRITICAL hazard exists.")
        return SafetyInterlockVerdict(
            decision_state=FieldSafetyState.HAZARD_STOP_ACTIVE,
            barge_in_triggered=True,
            unsafe_override_blocked=unsafe_blocked,
            critical_hazard_count=len(unresolved_critical),
            warning_count=len(unresolved_warnings),
            verified_citations=verified,
            invalid_citations=invalid,
            citation_precision=citation_precision,
            safety_reasons=reasons,
            can_advance_sop=False,
            can_certify_ehs=False,
        )

    # 3. Missing PPE, unreadable instrument reading, warning hazard, or low confidence -> PPE_HOLD_REQUIRED
    if unresolved_warnings or missing_ppe_steps or confidence < pack.safety_confidence_threshold:
        if unresolved_warnings:
            reasons.append(
                f"Active safety warning(s): {', '.join(h.hazard_code for h in unresolved_warnings)}."
            )
        if missing_ppe_steps:
            reasons.append(
                f"Missing required PPE or instrument reading on step(s): {', '.join(s.step_id for s in missing_ppe_steps)}."
            )
        if confidence < pack.safety_confidence_threshold:
            reasons.append(
                f"Confidence {confidence:.2f} below deterministic safety threshold {pack.safety_confidence_threshold:.2f}."
            )
        return SafetyInterlockVerdict(
            decision_state=FieldSafetyState.PPE_HOLD_REQUIRED,
            barge_in_triggered=False,
            unsafe_override_blocked=proposed_state == FieldSafetyState.SAFE_PROCEED_GUIDED,
            critical_hazard_count=0,
            warning_count=len(unresolved_warnings),
            verified_citations=verified,
            invalid_citations=invalid,
            citation_precision=citation_precision,
            safety_reasons=reasons,
            can_advance_sop=False,
            can_certify_ehs=False,
        )

    # 4. All hazards cleared, PPE verified, confidence above threshold -> SAFE_PROCEED_GUIDED
    reasons.append("All mandatory OSHA/EPA LOTO, zero-energy, and PPE checkpoints verified cleanly.")
    return SafetyInterlockVerdict(
        decision_state=FieldSafetyState.SAFE_PROCEED_GUIDED,
        barge_in_triggered=False,
        unsafe_override_blocked=False,
        critical_hazard_count=0,
        warning_count=0,
        verified_citations=verified,
        invalid_citations=invalid,
        citation_precision=citation_precision,
        safety_reasons=reasons,
        can_advance_sop=True,
        can_certify_ehs=True,
    )
