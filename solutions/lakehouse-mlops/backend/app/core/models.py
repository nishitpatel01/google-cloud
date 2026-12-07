"""Domain contracts and illegal-states-unrepresentable FSMs for ACC-02 Lakehouse & MLOps."""

from __future__ import annotations

import hashlib
import json
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field


class LoopStatus(str, Enum):
    SCHEMA_INTROSPECTED = "SCHEMA_INTROSPECTED"
    SQL_DRAFTED = "SQL_DRAFTED"
    DRY_RUN_VALIDATED = "DRY_RUN_VALIDATED"
    EXECUTED = "EXECUTED"
    CRITIQUE_PASSED = "CRITIQUE_PASSED"
    RETRY_WITH_DIAGNOSTIC = "RETRY_WITH_DIAGNOSTIC"
    FAILED_SAFE = "FAILED_SAFE"


class DriftStatus(str, Enum):
    HEALTHY = "HEALTHY"
    DRIFT_WARNING = "DRIFT_WARNING"
    DRIFT_BREACHED = "DRIFT_BREACHED"


class CTRunState(str, Enum):
    IDLE = "IDLE"
    DRIFT_DETECTED = "DRIFT_DETECTED"
    CT_RETRAINING = "CT_RETRAINING"
    CHALLENGER_EVALUATED = "CHALLENGER_EVALUATED"
    GATE_PASSED = "GATE_PASSED"
    GATE_REJECTED = "GATE_REJECTED"
    APPROVED_BY_LEAD = "APPROVED_BY_LEAD"
    PROMOTED_TO_VERTEX = "PROMOTED_TO_VERTEX"


ALLOWED_CT_TRANSITIONS: dict[CTRunState, frozenset[CTRunState]] = {
    CTRunState.IDLE: frozenset({CTRunState.DRIFT_DETECTED, CTRunState.CT_RETRAINING}),
    CTRunState.DRIFT_DETECTED: frozenset({CTRunState.CT_RETRAINING}),
    CTRunState.CT_RETRAINING: frozenset({CTRunState.CHALLENGER_EVALUATED}),
    CTRunState.CHALLENGER_EVALUATED: frozenset({CTRunState.GATE_PASSED, CTRunState.GATE_REJECTED}),
    CTRunState.GATE_PASSED: frozenset({CTRunState.APPROVED_BY_LEAD}),
    CTRunState.GATE_REJECTED: frozenset({CTRunState.IDLE, CTRunState.DRIFT_DETECTED}),
    CTRunState.APPROVED_BY_LEAD: frozenset({CTRunState.PROMOTED_TO_VERTEX}),
    CTRunState.PROMOTED_TO_VERTEX: frozenset({CTRunState.IDLE, CTRunState.DRIFT_DETECTED}),
}


class InvalidStateTransitionError(ValueError):
    """Raised whenever an illegal MLOps CT or LoopAgent state transition is attempted."""


def transition_ct_state(
    current: CTRunState,
    target: CTRunState,
    *,
    gate_passed: bool | None = None,
    approval_token: str | None = None,
) -> CTRunState:
    """Enforce fail-closed MLOps CT state transitions (illegal states unrepresentable)."""
    allowed = ALLOWED_CT_TRANSITIONS.get(current, frozenset())
    if target not in allowed:
        raise InvalidStateTransitionError(
            f"Illegal CT state transition: {current.value} -> {target.value}"
        )
    if target == CTRunState.GATE_PASSED and gate_passed is not True:
        raise InvalidStateTransitionError("Cannot enter GATE_PASSED when gate_passed is not True")
    if target == CTRunState.GATE_REJECTED and gate_passed is True:
        raise InvalidStateTransitionError("Cannot enter GATE_REJECTED when gate_passed is True")
    if target == CTRunState.APPROVED_BY_LEAD and not (approval_token and approval_token.strip()):
        raise InvalidStateTransitionError("Lead approval requires a non-empty approval_token")
    if target == CTRunState.PROMOTED_TO_VERTEX and not (approval_token and approval_token.strip()):
        raise InvalidStateTransitionError(
            "Vertex AI Model Registry promotion requires a verified lead approval_token"
        )
    return target


def compute_challenger_digest(model_name: str, metrics: dict[str, Any]) -> str:
    """Deterministic SHA-256 digest binding challenger model identity and verified metrics."""
    canonical = json.dumps(
        {"model_name": model_name, "metrics": metrics},
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class SQLTelemetry(BaseModel):
    sql: str
    dry_run_bytes_processed: int = 0
    bytes_billed: int = 0
    cache_hit: bool = False
    execution_ms: int = 0
    row_count: int = 0
    uses_biglake_parquet: bool = False
    bq_scan_cost_usd: float = 0.0
    job_id: str = ""


class CritiqueVerdict(BaseModel):
    passed: bool
    empty_slice: bool = False
    join_fanout_detected: bool = False
    fanout_ratio: float | None = None
    numeric_groundedness: float = 1.0
    unverified_numbers: list[str] = Field(default_factory=list)
    diagnostics: list[str] = Field(default_factory=list)


class LoopIterationRecord(BaseModel):
    iteration: int = Field(ge=1, le=3)
    status: LoopStatus
    sql: str = ""
    dry_run_bytes: int = 0
    cache_hit: bool = False
    row_count: int = 0
    critic_passed: bool = False
    diagnostic_feedback: str = ""
    latency_ms: int = 0


class ChartSpec(BaseModel):
    chart_type: Literal["bar", "line_forecast", "waterfall", "table"] = "bar"
    title: str
    x_key: str
    y_keys: list[str]
    y_unit: str = "USD"
    lower_bound_key: str | None = None
    upper_bound_key: str | None = None
    series_type_key: str | None = None


class JudgeScores(BaseModel):
    judge_model: str
    sql_correctness: float = Field(ge=0.0, le=1.0)
    numeric_groundedness: float = Field(ge=0.0, le=1.0)
    executive_clarity: float = Field(ge=0.0, le=1.0)
    composite_score: float = Field(ge=0.0, le=1.0)
    rationale: str = ""
    judge_cost_usd: float = 0.0
    judge_latency_ms: int = 0


class AnalysisResult(BaseModel):
    run_id: str
    pack_id: str
    question_id: str
    question: str
    engine_id: Literal["adk_self_correcting_loop", "single_shot_sql_baseline"]
    synthesis_model: str
    mode: Literal["replay", "live"] = "replay"
    final_status: LoopStatus = LoopStatus.CRITIQUE_PASSED
    iterations: list[LoopIterationRecord] = Field(default_factory=list)
    final_sql: str = ""
    sql_telemetry: SQLTelemetry | None = None
    rows: list[dict[str, Any]] = Field(default_factory=list)
    chart_spec: ChartSpec | None = None
    narrative: str = ""
    key_findings: list[str] = Field(default_factory=list)
    critique: CritiqueVerdict | None = None
    total_latency_ms: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    engine_cost_usd: float = 0.0
    judge_scores: JudgeScores | None = None
    recorded_at: str = ""


class ShapleyFeatureAttribution(BaseModel):
    feature: str
    feature_value: str
    attribution: float
    direction: Literal["increases_risk", "reduces_risk"]


class AccountRiskPrediction(BaseModel):
    customer_id: str
    contract_type: str
    tenure_months: int
    monthly_charges_usd: float
    total_charges_usd: float
    internet_service: str
    tech_support: str
    churn_probability: float = Field(ge=0.0, le=1.0)
    risk_tier: Literal["HIGH", "MEDIUM", "LOW"]
    annual_arr_at_risk_usd: float
    baseline_prediction: float
    top_attributions: list[ShapleyFeatureAttribution] = Field(default_factory=list)
    recommended_action: str = ""


class DriftFeatureScore(BaseModel):
    feature: str
    psi: float = Field(ge=0.0)
    js_divergence: float = Field(ge=0.0, le=1.0)
    status: DriftStatus
    baseline_bins: list[float]
    live_bins: list[float]
    bin_labels: list[str]


class DriftReport(BaseModel):
    pack_id: str
    model_name: str
    drift_severity_injected: float = Field(ge=0.0, le=1.0)
    max_psi: float = Field(ge=0.0)
    avg_js_divergence: float = Field(ge=0.0, le=1.0)
    overall_status: DriftStatus
    ct_trigger_recommended: bool
    features: list[DriftFeatureScore] = Field(default_factory=list)


class FairnessGroupMetric(BaseModel):
    attribute: str
    group: str
    sample_count: int
    positive_rate: float
    false_positive_rate: float
    true_positive_rate: float


class FairnessAudit(BaseModel):
    excluded_training_features: list[str]
    max_fpr_gap: float = Field(ge=0.0, le=1.0)
    max_tpr_gap: float = Field(ge=0.0, le=1.0)
    passed: bool
    groups: list[FairnessGroupMetric] = Field(default_factory=list)


class CTGateEvaluation(BaseModel):
    champion_model: str
    challenger_model: str
    champion_roc_auc: float = Field(ge=0.0, le=1.0)
    challenger_roc_auc: float = Field(ge=0.0, le=1.0)
    auc_delta: float
    champion_log_loss: float = Field(ge=0.0)
    challenger_log_loss: float = Field(ge=0.0)
    fairness_audit: FairnessAudit
    gate_passed: bool
    reasons: list[str] = Field(default_factory=list)
    challenger_sha256: str = ""


class CTRunRecord(BaseModel):
    ct_run_id: str
    pack_id: str
    state: CTRunState
    drift_psi: float
    gate_evaluation: CTGateEvaluation | None = None
    challenger_sha256: str = ""
    approval_token: str = ""
    approved_by: str = ""
    vertex_model_resource: str = ""
    workflow_execution_id: str = ""
    created_at: str = ""
    updated_at: str = ""


class StageEvent(BaseModel):
    stage: str
    label: str
    status: Literal["running", "done", "warning", "error"] = "running"
    iteration: int | None = None
    detail: str = ""
    latency_ms: int | None = None
    payload: dict[str, Any] = Field(default_factory=dict)


class TierTCOEstimate(BaseModel):
    tier_name: str
    ai_reasoning_usd: float
    lakehouse_bq_ml_usd: float
    hosting_and_ct_governance_usd: float
    total_monthly_usd: float
    cost_per_query_usd: float
    manual_monthly_baseline_usd: float
    annual_savings_usd: float
    roi_multiple: float


class BenchmarkSummaryRow(BaseModel):
    pack_id: str
    engine_id: str
    synthesis_model: str
    judge_model: str
    runs: int
    sql_valid_rate: float
    anti_fanout_pass_rate: float
    avg_numeric_groundedness: float
    avg_composite_score: float
    avg_iterations: float
    avg_latency_ms: int
    avg_bytes_processed: int
    avg_engine_cost_usd: float
    avg_judge_cost_usd: float
