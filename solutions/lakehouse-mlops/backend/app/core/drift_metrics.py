"""Pure O(B) Population Stability Index (PSI), JS divergence, drift simulator & fairness CT gate."""

from __future__ import annotations

import math
import re

from app.core.models import (
    CTGateEvaluation,
    DriftFeatureScore,
    DriftReport,
    DriftStatus,
    FairnessAudit,
    compute_challenger_digest,
)

# Protected demographic attributes that MUST NEVER enter ML training feature SQL
SENSITIVE_EXCLUDED_FEATURES: frozenset[str] = frozenset(
    {
        "gender",
        "seniorcitizen",
        "senior_citizen",
        "age_group",
        "race",
        "ethnicity",
    }
)

PSI_WARNING_THRESHOLD = 0.10
PSI_BREACH_THRESHOLD = 0.20
MIN_CHALLENGER_AUC = 0.75
MAX_AUC_REGRESSION = 0.005
MAX_FPR_DISPARITY = 0.10
MAX_TPR_DISPARITY = 0.12

_EPS = 1e-6


def _normalize_probs(bins: list[float]) -> list[float]:
    if not bins:
        raise ValueError("Probability bin list must not be empty")
    clamped = [max(0.0, float(x)) for x in bins]
    total = sum(clamped)
    if total <= 0.0:
        raise ValueError("Probability bin sum must be strictly positive")
    return [max(_EPS, x / total) for x in clamped]


def compute_psi(expected: list[float], actual: list[float]) -> float:
    """Compute Population Stability Index in O(B) time over B aligned histogram bins."""
    if len(expected) != len(actual):
        raise ValueError(f"Bin length mismatch: expected={len(expected)} vs actual={len(actual)}")
    p = _normalize_probs(expected)
    q = _normalize_probs(actual)
    psi = sum((qi - pi) * math.log(qi / pi) for pi, qi in zip(p, q))
    return round(max(0.0, psi), 4)


def compute_js_divergence(expected: list[float], actual: list[float]) -> float:
    """Compute base-2 Jensen-Shannon divergence (bounded in [0.0, 1.0]) in O(B) time."""
    if len(expected) != len(actual):
        raise ValueError(f"Bin length mismatch: expected={len(expected)} vs actual={len(actual)}")
    p = _normalize_probs(expected)
    q = _normalize_probs(actual)
    m = [(pi + qi) * 0.5 for pi, qi in zip(p, q)]
    kl_pm = sum(pi * math.log2(pi / mi) for pi, mi in zip(p, m))
    kl_qm = sum(qi * math.log2(qi / mi) for qi, mi in zip(q, m))
    jsd = 0.5 * (kl_pm + kl_qm)
    return round(min(1.0, max(0.0, jsd)), 4)


def classify_drift(psi_value: float) -> DriftStatus:
    """Map PSI score onto canonical DriftStatus tiers."""
    if psi_value >= PSI_BREACH_THRESHOLD:
        return DriftStatus.DRIFT_BREACHED
    if psi_value >= PSI_WARNING_THRESHOLD:
        return DriftStatus.DRIFT_WARNING
    return DriftStatus.HEALTHY


def simulate_feature_drift(
    baseline_bins: list[float],
    severity: float,
    *,
    shift_direction: str = "right",
) -> list[float]:
    """Deterministically perturb a feature distribution to simulate pricing/usage covariate shift.

    severity=0.0 returns the baseline distribution unchanged; severity=1.0 applies a strong
    monotone mass shift toward the high-risk tail.
    """
    sev = min(1.0, max(0.0, float(severity)))
    probs = _normalize_probs(baseline_bins)
    n = len(probs)
    if n <= 1 or sev == 0.0:
        return [round(x, 4) for x in probs]

    shifted: list[float] = []
    for idx, p in enumerate(probs):
        pos = idx / (n - 1) if shift_direction == "right" else (n - 1 - idx) / (n - 1)
        # Exponential tilting smoothly increases mass toward high-risk tail bins
        weight = math.exp(sev * 2.6 * (pos - 0.5))
        shifted.append(p * weight)

    norm = _normalize_probs(shifted)
    return [round(x, 4) for x in norm]


def build_drift_report(
    *,
    pack_id: str,
    model_name: str,
    baseline_features: dict[str, dict[str, list]],
    severity: float = 0.0,
) -> DriftReport:
    """Evaluate PSI & JS divergence across monitored numeric/categorical model features."""
    scores: list[DriftFeatureScore] = []
    for feat_name, spec in baseline_features.items():
        base_bins = [float(x) for x in spec["bins"]]
        labels = [str(x) for x in spec["labels"]]
        direction = str(spec.get("drift_direction", "right"))
        live_bins = simulate_feature_drift(base_bins, severity, shift_direction=direction)
        psi = compute_psi(base_bins, live_bins)
        jsd = compute_js_divergence(base_bins, live_bins)
        scores.append(
            DriftFeatureScore(
                feature=feat_name,
                psi=psi,
                js_divergence=jsd,
                status=classify_drift(psi),
                baseline_bins=[round(x, 4) for x in _normalize_probs(base_bins)],
                live_bins=live_bins,
                bin_labels=labels,
            )
        )

    max_psi = max((s.psi for s in scores), default=0.0)
    avg_jsd = round(sum(s.js_divergence for s in scores) / len(scores), 4) if scores else 0.0
    overall = classify_drift(max_psi)
    return DriftReport(
        pack_id=pack_id,
        model_name=model_name,
        drift_severity_injected=round(min(1.0, max(0.0, severity)), 2),
        max_psi=max_psi,
        avg_js_divergence=avg_jsd,
        overall_status=overall,
        ct_trigger_recommended=(overall == DriftStatus.DRIFT_BREACHED),
        features=scores,
    )


def assert_no_sensitive_features(feature_columns: list[str]) -> list[str]:
    """Return any protected demographic columns accidentally passed into training features."""
    found = [
        col for col in feature_columns if col.strip().lower() in SENSITIVE_EXCLUDED_FEATURES
    ]
    return sorted(found)


def assert_sql_excludes_sensitive_features(train_sql: str) -> list[str]:
    """Static guardrail ensuring BQML CREATE MODEL SELECT list omits protected demographic fields."""
    # Extract the SELECT ... FROM block inside CREATE MODEL ... AS SELECT ... FROM
    match = re.search(r"\bAS\s+SELECT\b(.*?)\bFROM\b", train_sql, re.IGNORECASE | re.DOTALL)
    if not match:
        return ["CREATE MODEL statement missing 'AS SELECT ... FROM' feature projection"]
    select_clause = match.group(1)
    if re.search(r"\bSELECT\s+\*|\*", select_clause):
        return ["BQML training SQL must list explicit feature columns (SELECT * forbidden for fairness)"]
    tokens = {t.lower() for t in re.findall(r"\b[a-zA-Z_][a-zA-Z0-9_]*\b", select_clause)}
    violations = sorted(tokens & SENSITIVE_EXCLUDED_FEATURES)
    return [f"Protected attribute {v!r} found in BQML training SELECT list" for v in violations]


def evaluate_ct_promotion_gate(
    *,
    champion_model: str,
    challenger_model: str,
    champion_roc_auc: float,
    challenger_roc_auc: float,
    champion_log_loss: float,
    challenger_log_loss: float,
    fairness_audit: FairnessAudit,
) -> CTGateEvaluation:
    """Deterministic Champion vs. Challenger AUC + Demographic Fairness promotion gate (Invariant I3)."""
    reasons: list[str] = []
    auc_delta = round(challenger_roc_auc - champion_roc_auc, 4)

    if challenger_roc_auc < MIN_CHALLENGER_AUC:
        reasons.append(
            f"Challenger ROC-AUC ({challenger_roc_auc:.4f}) is below absolute floor ({MIN_CHALLENGER_AUC:.2f})"
        )
    if challenger_roc_auc < champion_roc_auc - MAX_AUC_REGRESSION:
        reasons.append(
            f"Challenger ROC-AUC ({challenger_roc_auc:.4f}) regressed beyond allowed tolerance vs. "
            f"Champion ({champion_roc_auc:.4f})"
        )
    if fairness_audit.max_fpr_gap > MAX_FPR_DISPARITY:
        reasons.append(
            f"Post-hoc demographic FPR gap ({fairness_audit.max_fpr_gap:.3f}) exceeds ceiling ({MAX_FPR_DISPARITY:.2f})"
        )
    if fairness_audit.max_tpr_gap > MAX_TPR_DISPARITY:
        reasons.append(
            f"Post-hoc demographic TPR gap ({fairness_audit.max_tpr_gap:.3f}) exceeds ceiling ({MAX_TPR_DISPARITY:.2f})"
        )
    if not fairness_audit.passed:
        reasons.append("Post-hoc fairness audit reported failed equity compliance")

    gate_passed = len(reasons) == 0
    if gate_passed:
        reasons.append(
            f"Gate PASSED: Challenger ROC-AUC {challenger_roc_auc:.4f} (delta {auc_delta:+.4f}), "
            f"FPR gap {fairness_audit.max_fpr_gap:.3f} <= {MAX_FPR_DISPARITY:.2f}, "
            f"TPR gap {fairness_audit.max_tpr_gap:.3f} <= {MAX_TPR_DISPARITY:.2f}."
        )

    digest = compute_challenger_digest(
        challenger_model,
        {
            "challenger_roc_auc": round(challenger_roc_auc, 4),
            "challenger_log_loss": round(challenger_log_loss, 4),
            "max_fpr_gap": round(fairness_audit.max_fpr_gap, 4),
            "max_tpr_gap": round(fairness_audit.max_tpr_gap, 4),
            "gate_passed": gate_passed,
        },
    )
    return CTGateEvaluation(
        champion_model=champion_model,
        challenger_model=challenger_model,
        champion_roc_auc=round(champion_roc_auc, 4),
        challenger_roc_auc=round(challenger_roc_auc, 4),
        auc_delta=auc_delta,
        champion_log_loss=round(champion_log_loss, 4),
        challenger_log_loss=round(challenger_log_loss, 4),
        fairness_audit=fairness_audit,
        gate_passed=gate_passed,
        reasons=reasons,
        challenger_sha256=digest,
    )
