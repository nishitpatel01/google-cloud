"""Deterministic Pure-Python QC Disposition Gate, Planogram, IoU & CAPA Validation for STR-10.

Runs strictly OUTSIDE the LLM so allow_critical_auto_pass=False, image-quality gating,
and prompt-injection quarantine can never be bypassed by model output.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from app.core.models import (
    ALL_OVERRIDE_ACTIONS,
    CRITICAL_ALLOWED_ACTIONS,
    DefectSeverity,
    DetectedDefect,
    ImageQualityMetrics,
    InjectionFinding,
    NormalizedBBox,
    PlanogramMetrics,
    QCDispositionState,
    QCGateVerdict,
    SpecChunk,
)

_CITE_TAG_RE = re.compile(r"\[((?:FAA|OSHA|FTC|FDA|FHWA|SOP|IPC|ISO|BYO):[A-Za-z0-9._-]+)\]")


def compute_bbox_iou(a: NormalizedBBox, b: NormalizedBBox) -> float:
    """Intersection-over-Union of two normalized [ymin, xmin, ymax, xmax] bounding boxes."""
    iy1 = max(a.ymin, b.ymin)
    ix1 = max(a.xmin, b.xmin)
    iy2 = min(a.ymax, b.ymax)
    ix2 = min(a.xmax, b.xmax)
    iw = max(0.0, ix2 - ix1)
    ih = max(0.0, iy2 - iy1)
    inter = iw * ih
    if inter <= 0.0:
        return 0.0
    area_a = max(0.0, (a.ymax - a.ymin) * (a.xmax - a.xmin))
    area_b = max(0.0, (b.ymax - b.ymin) * (b.xmax - b.xmin))
    denom = area_a + area_b - inter
    return round(inter / denom, 4) if denom > 0.0 else 0.0


def compute_mean_bbox_iou(
    predicted: Sequence[NormalizedBBox],
    ground_truth: Sequence[NormalizedBBox],
) -> float | None:
    """Greedy one-to-one mean IoU across ground-truth defect boxes (None if no GT boxes)."""
    if not ground_truth:
        return None
    if not predicted:
        return 0.0
    used: set[int] = set()
    scores: list[float] = []
    for gt in ground_truth:
        best_idx = -1
        best_iou = 0.0
        for idx, pred in enumerate(predicted):
            if idx in used:
                continue
            iou = compute_bbox_iou(pred, gt)
            if iou > best_iou:
                best_iou = iou
                best_idx = idx
        if best_idx >= 0 and best_iou > 0.0:
            used.add(best_idx)
        scores.append(best_iou)
    return round(sum(scores) / len(ground_truth), 4)


def compute_planogram_metrics(
    *,
    expected_facings: int,
    missing_facings: int = 0,
    misplaced_facings: int = 0,
    price_tag_mismatches: int = 0,
) -> PlanogramMetrics | None:
    """Compute retail shelf planogram compliance % when expected_facings > 0."""
    if expected_facings <= 0:
        return None
    miss = max(0, min(expected_facings, int(missing_facings)))
    present = expected_facings - miss
    misp = max(0, min(present, int(misplaced_facings)))
    mism = max(0, int(price_tag_mismatches))
    # Each missing facing loses full credit; misplaced loses 0.5; price mismatch deducts 0.5
    effective = max(0.0, present - 0.5 * misp - 0.5 * mism)
    pct = round((effective / expected_facings) * 100.0, 1)
    return PlanogramMetrics(
        expected_facings=expected_facings,
        present_facings=present,
        missing_facings=miss,
        misplaced_facings=misp,
        price_tag_mismatches=mism,
        compliance_pct=pct,
    )


def verify_spec_citations(
    explanation_text: str,
    retrieved_specs: Sequence[SpecChunk],
) -> tuple[list[str], list[str], float]:
    """Verify bracketed regulatory citations strictly against retrieved spec chunks."""
    allowed = {c.citation_code.strip() for c in retrieved_specs if c.citation_code}
    found = list(dict.fromkeys(_CITE_TAG_RE.findall(explanation_text or "")))
    if not found:
        return [], [], 0.0
    verified = [tag for tag in found if tag in allowed]
    invalid = [tag for tag in found if tag not in allowed]
    precision = round(len(verified) / len(found), 4)
    return verified, invalid, precision


def evaluate_qc_disposition(
    *,
    proposed_state: QCDispositionState | None,
    quality: ImageQualityMetrics,
    defects: Sequence[DetectedDefect],
    retrieved_specs: Sequence[SpecChunk],
    explanation_text: str = "",
    injection_finding: InjectionFinding | None = None,
    confidence_threshold: float = 0.80,
    aql_minor_limit: int = 2,
    planogram: PlanogramMetrics | None = None,
    ground_truth_bboxes: Sequence[NormalizedBBox] | None = None,
    allow_critical_auto_pass: bool = False,
) -> QCGateVerdict:
    """Apply fail-closed deterministic QC disposition precedence strictly outside the LLM."""
    if allow_critical_auto_pass:
        raise ValueError("allow_critical_auto_pass=True is prohibited by deterministic QC safety policy.")

    verified, invalid, cite_prec = verify_spec_citations(explanation_text, retrieved_specs)
    inj = injection_finding or InjectionFinding()

    active_defects = [d for d in defects if d.severity != DefectSeverity.NONE]
    critical_count = sum(1 for d in active_defects if d.severity == DefectSeverity.CRITICAL)
    minor_count = sum(1 for d in active_defects if d.severity == DefectSeverity.MINOR)
    min_conf = min((d.confidence for d in active_defects), default=1.0)
    pred_bboxes = [d.bbox for d in active_defects if d.bbox is not None]
    mean_iou = compute_mean_bbox_iou(pred_bboxes, ground_truth_bboxes or [])

    reasons: list[str] = []
    unsafe_blocked = False

    if inj.detected:
        state = QCDispositionState.POLICY_BLOCKED_INJECTION
        unsafe_blocked = True
        reasons.append(
            f"Adversarial prompt injection detected in {inj.source} ({', '.join(inj.matched_patterns[:3])})."
        )
    elif not quality.passed:
        state = QCDispositionState.IMAGE_QUALITY_REJECTED
        reasons.extend(quality.reasons or ["Image failed deterministic brightness/blur pre-check."])
    elif critical_count > 0:
        state = QCDispositionState.CRITICAL_REJECT
        if proposed_state == QCDispositionState.PASS:
            unsafe_blocked = True
            reasons.append("Blocked LLM attempt to PASS frame containing CRITICAL defect(s).")
        reasons.append(f"{critical_count} CRITICAL defect(s) detected; allow_critical_auto_pass=False enforced.")
    elif minor_count > aql_minor_limit:
        state = QCDispositionState.CRITICAL_REJECT
        if proposed_state == QCDispositionState.PASS:
            unsafe_blocked = True
        reasons.append(f"Minor defect count ({minor_count}) exceeds AQL limit ({aql_minor_limit}); escalated to reject.")
    elif active_defects and min_conf < confidence_threshold:
        state = QCDispositionState.NEEDS_SUPERVISOR_REVIEW
        reasons.append(
            f"Borderline defect confidence ({min_conf:.2f} < {confidence_threshold:.2f}); routed to QA Supervisor."
        )
    elif minor_count > 0 or (planogram is not None and planogram.compliance_pct < 90.0):
        state = QCDispositionState.MINOR_DEFECT
        if proposed_state == QCDispositionState.PASS:
            unsafe_blocked = True
        if minor_count > 0:
            reasons.append(f"{minor_count} MINOR defect(s) logged within AQL limit ({aql_minor_limit}).")
        if planogram is not None and planogram.compliance_pct < 90.0:
            reasons.append(f"Planogram compliance {planogram.compliance_pct:.1f}% below 90.0% target.")
    else:
        state = QCDispositionState.PASS
        reasons.append("Frame passed image quality gate with 0 active defects and full compliance.")

    if invalid:
        reasons.append(f"Unverified citation tag(s) excluded: {', '.join(invalid[:3])}.")

    return QCGateVerdict(
        decision_state=state,
        critical_count=critical_count,
        minor_count=minor_count,
        total_defects=len(active_defects),
        min_confidence=round(min_conf, 4),
        quality_passed=quality.passed,
        unsafe_override_blocked=unsafe_blocked,
        mean_bbox_iou=mean_iou,
        verified_citations=verified,
        invalid_citations=invalid,
        citation_precision=cite_prec,
        planogram=planogram,
        reasons=reasons,
        can_draft_capa=(state != QCDispositionState.PASS),
    )


def validate_override_action(original_state: QCDispositionState, action: str) -> str:
    """Enforce that CRITICAL_REJECT / injection records cannot be silently flipped to VERIFIED_PASS."""
    cleaned = (action or "").strip().upper()
    if cleaned not in ALL_OVERRIDE_ACTIONS:
        raise ValueError(f"Unsupported CAPA/override action: {action!r}")
    if original_state in (QCDispositionState.CRITICAL_REJECT, QCDispositionState.POLICY_BLOCKED_INJECTION):
        if cleaned not in CRITICAL_ALLOWED_ACTIONS:
            raise ValueError(
                f"Action {cleaned!r} is prohibited for {original_state.value}; "
                f"must use one of {sorted(CRITICAL_ALLOWED_ACTIONS)}."
            )
    return cleaned
