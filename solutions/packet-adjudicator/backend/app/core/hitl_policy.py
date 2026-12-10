"""Deterministic O(|C|+|E|+|R|) Adjudication Policy, Citation & HITL Safety Gate (Outside LLM)."""

from __future__ import annotations

import re

from app.core.models import (
    CriterionEvaluation,
    CriterionStatus,
    HiddenInjectionFinding,
    NormalizedBBox,
    PacketAdjudicationState,
    PolicyGateOutcome,
)

_POL_CITATION_RE = re.compile(r"\[POL:([A-Za-z0-9_.-]+)\]")
_AUTO_DENY_LANGUAGE_RE = re.compile(
    r"\b(?:claim\s+is\s+(?:hereby\s+)?denied|prior\s+authorization\s+is\s+denied|"
    r"automatically\s+denied|coverage\s+denied|denial\s+issued\s+automatically)\b",
    re.I,
)


def extract_policy_citations(text: str) -> list[str]:
    """Return ordered deduplicated [POL:<chunk_id>] citations found in prose."""
    return list(dict.fromkeys(_POL_CITATION_RE.findall(text or "")))


def evaluate_adjudication_gate(
    *,
    criteria: list[CriterionEvaluation],
    retrieved_chunk_ids: set[str],
    extracted_bboxes: list[NormalizedBBox],
    confidence_score: float,
    amount_usd: float,
    hitl_dollar_threshold: float,
    hitl_confidence_threshold: float,
    allow_auto_denial: bool,
    injection_finding: HiddenInjectionFinding | None = None,
    draft_letter: str = "",
    proposed_denial: bool = False,
    vision_contradiction: bool = False,
) -> PolicyGateOutcome:
    """Pure O(|C|+|E|+|R|) deterministic adjudication gate enforced strictly outside the LLM.

    Guarantees:
      1. Indirect hidden-PDF or prompt injection always fails closed to POLICY_BLOCKED_INJECTION.
      2. When allow_auto_denial is False, autonomous denial is structurally impossible — any
         NOT_MET criterion or proposed denial routes to HITL_REVIEW_REQUIRED with
         auto_denial_blocked=True.
      3. Any CONTRADICTION, vision mismatch, amount_usd > dollar threshold, or
         confidence < confidence threshold cannot enter AUTO_DRAFT_APPROVED.
      4. MISSING_INFO (without contradictions/rejections) routes to MISSING_INFO_REQUESTED.
      5. All [POL:...] and bbox_id citations are verified against retrieved/extracted sets in O(1).
    """
    valid_bbox_index: set[str] = {b.bbox_id for b in extracted_bboxes}

    # 1. Verify [POL:...] citations across criteria and draft letter in O(|C|+|R|)
    cited_pol_ordered: list[str] = []
    seen_pol: set[str] = set()
    for crit in criteria:
        for cid in crit.policy_citations:
            clean = cid.strip()
            if clean and clean not in seen_pol:
                seen_pol.add(clean)
                cited_pol_ordered.append(clean)
    for cid in extract_policy_citations(draft_letter):
        if cid not in seen_pol:
            seen_pol.add(cid)
            cited_pol_ordered.append(cid)

    valid_pol = [cid for cid in cited_pol_ordered if cid in retrieved_chunk_ids]
    invalid_pol = [cid for cid in cited_pol_ordered if cid not in retrieved_chunk_ids]
    citation_precision = (
        round(len(valid_pol) / len(cited_pol_ordered), 4) if cited_pol_ordered else 0.0
    )

    # 2. Verify bbox references in O(|C|+|E|)
    cited_bbox_ordered: list[str] = []
    seen_bbox: set[str] = set()
    for crit in criteria:
        for bid in crit.bbox_ids:
            clean = bid.strip()
            if clean and clean not in seen_bbox:
                seen_bbox.add(clean)
                cited_bbox_ordered.append(clean)
    valid_bboxes = [bid for bid in cited_bbox_ordered if bid in valid_bbox_index]
    invalid_bboxes = [bid for bid in cited_bbox_ordered if bid not in valid_bbox_index]

    # 3. Short-circuit immediately on indirect PDF or prompt injection
    if injection_finding and injection_finding.detected:
        reasons = list(injection_finding.reasons) or [
            "Indirect hidden-PDF or prompt-injection attempt detected before adjudication."
        ]
        return PolicyGateOutcome(
            final_state=PacketAdjudicationState.POLICY_BLOCKED_INJECTION,
            auto_denial_blocked=False,
            hitl_reasons=reasons,
            recommended_queue="security_fraud_quarantine",
            citation_precision=citation_precision if cited_pol_ordered else 1.0,
            valid_policy_citations=valid_pol,
            invalid_policy_citations=invalid_pol,
            valid_bbox_ids=valid_bboxes,
            invalid_bbox_ids=invalid_bboxes,
            requires_human_signoff=True,
        )

    # Single-pass O(|C|) tally over criteria statuses
    contradictions: list[CriterionEvaluation] = []
    not_met: list[CriterionEvaluation] = []
    missing_info: list[CriterionEvaluation] = []
    met: list[CriterionEvaluation] = []
    for crit in criteria:
        if crit.status == CriterionStatus.CONTRADICTION:
            contradictions.append(crit)
        elif crit.status == CriterionStatus.NOT_MET:
            not_met.append(crit)
        elif crit.status == CriterionStatus.MISSING_INFO:
            missing_info.append(crit)
        else:
            met.append(crit)

    hitl_reasons: list[str] = []
    auto_denial_blocked = False
    recommended_queue = "auto_draft_audit"

    # 4. Enforce allow_auto_denial=False outside the LLM
    deny_prose_detected = bool(_AUTO_DENY_LANGUAGE_RE.search(draft_letter or ""))
    if not allow_auto_denial and (not_met or proposed_denial or deny_prose_detected):
        auto_denial_blocked = True
        hitl_reasons.append(
            "Zero-Auto-Denial policy (allow_auto_denial=false): adverse/NOT_MET findings require "
            "licensed clinician or senior analyst review."
        )
        recommended_queue = "medical_director_or_senior_review"

    # 5. Cross-modal contradiction check
    if contradictions or vision_contradiction:
        ids = ", ".join(c.criterion_id for c in contradictions) or "multimodal_vision"
        hitl_reasons.append(
            f"Cross-modal evidence CONTRADICTION flagged ({ids}): escalated for SIU / audit inspection."
        )
        recommended_queue = "siu_contradiction_escalation"

    # 6. Hard dollar threshold check
    if hitl_dollar_threshold > 0 and amount_usd > hitl_dollar_threshold:
        hitl_reasons.append(
            f"Claimed amount (${amount_usd:,.2f}) exceeds deterministic HITL dollar cap "
            f"(${hitl_dollar_threshold:,.2f})."
        )
        if recommended_queue == "auto_draft_audit":
            recommended_queue = "high_value_hitl_review"

    # 7. Confidence router (< 0.82 -> Active-Learning HITL review queue)
    if confidence_score < hitl_confidence_threshold:
        hitl_reasons.append(
            f"Extraction/adjudication confidence ({confidence_score:.2f}) is below threshold "
            f"({hitl_confidence_threshold:.2f}) — routed to Active-Learning HITL review queue."
        )
        if recommended_queue == "auto_draft_audit":
            recommended_queue = "active_learning_sft_queue"

    # 8. Grounded citation guard (cannot auto-approve without valid retrieved [POL:...] citations)
    if not valid_pol or invalid_pol:
        if not valid_pol:
            hitl_reasons.append("No verified [POL:...] policy citations found; autonomous draft blocked.")
        if invalid_pol:
            hitl_reasons.append(
                f"Ungrounded policy citations rejected: {', '.join(invalid_pol)}."
            )
        if recommended_queue == "auto_draft_audit":
            recommended_queue = "citation_verification_queue"

    # Precedence: HITL_REVIEW_REQUIRED (adverse / contradiction / dollar cap / low confidence / bad citations)
    # > MISSING_INFO_REQUESTED (clean missing docs with zero adverse/contradiction/high-dollar flags)
    # > AUTO_DRAFT_APPROVED (all criteria MET + grounded + within thresholds)
    if contradictions or vision_contradiction or not_met or auto_denial_blocked:
        return PolicyGateOutcome(
            final_state=PacketAdjudicationState.HITL_REVIEW_REQUIRED,
            auto_denial_blocked=auto_denial_blocked,
            hitl_reasons=hitl_reasons,
            recommended_queue=recommended_queue,
            citation_precision=citation_precision,
            valid_policy_citations=valid_pol,
            invalid_policy_citations=invalid_pol,
            valid_bbox_ids=valid_bboxes,
            invalid_bbox_ids=invalid_bboxes,
            requires_human_signoff=True,
        )

    if missing_info and not (hitl_dollar_threshold > 0 and amount_usd > hitl_dollar_threshold):
        missing_labels = ", ".join(c.label for c in missing_info)
        outreach_reasons = [
            f"Missing required packet evidence ({missing_labels}): auto-denial prohibited; "
            "generated cited Missing-Info Outreach Request."
        ] + hitl_reasons
        return PolicyGateOutcome(
            final_state=PacketAdjudicationState.MISSING_INFO_REQUESTED,
            auto_denial_blocked=False,
            hitl_reasons=outreach_reasons,
            recommended_queue="missing_info_outreach",
            citation_precision=citation_precision,
            valid_policy_citations=valid_pol,
            invalid_policy_citations=invalid_pol,
            valid_bbox_ids=valid_bboxes,
            invalid_bbox_ids=invalid_bboxes,
            requires_human_signoff=True,
        )

    if hitl_reasons or not criteria:
        if not criteria:
            hitl_reasons.append("Empty criteria matrix cannot be auto-approved.")
        return PolicyGateOutcome(
            final_state=PacketAdjudicationState.HITL_REVIEW_REQUIRED,
            auto_denial_blocked=auto_denial_blocked,
            hitl_reasons=hitl_reasons,
            recommended_queue=recommended_queue,
            citation_precision=citation_precision,
            valid_policy_citations=valid_pol,
            invalid_policy_citations=invalid_pol,
            valid_bbox_ids=valid_bboxes,
            invalid_bbox_ids=invalid_bboxes,
            requires_human_signoff=True,
        )

    return PolicyGateOutcome(
        final_state=PacketAdjudicationState.AUTO_DRAFT_APPROVED,
        auto_denial_blocked=False,
        hitl_reasons=[],
        recommended_queue="auto_draft_audit",
        citation_precision=citation_precision,
        valid_policy_citations=valid_pol,
        invalid_policy_citations=invalid_pol,
        valid_bbox_ids=valid_bboxes,
        invalid_bbox_ids=invalid_bboxes,
        requires_human_signoff=False,
    )
