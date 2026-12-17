"""Domain contracts & illegal-states-unrepresentable FSMs for STR-10 Vision QC Pipeline."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def compute_payload_sha256(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


# ── Illegal-States-Unrepresentable FSMs ───────────────────────────────────────


class QCDispositionState(str, Enum):
    """Terminal QC states. Note: CRITICAL_DEFECT_AUTO_PASSED is structurally unrepresentable."""

    IDLE = "IDLE"
    INSPECTING = "INSPECTING"
    PASS = "PASS"
    MINOR_DEFECT = "MINOR_DEFECT"
    CRITICAL_REJECT = "CRITICAL_REJECT"
    NEEDS_SUPERVISOR_REVIEW = "NEEDS_SUPERVISOR_REVIEW"
    IMAGE_QUALITY_REJECTED = "IMAGE_QUALITY_REJECTED"
    POLICY_BLOCKED_INJECTION = "POLICY_BLOCKED_INJECTION"


class QCOverrideState(str, Enum):
    """Two-Click SHA-256 QA Supervisor Override & CAPA Ticket FSM."""

    OPEN = "OPEN"
    OVERRIDE_DRAFTED = "OVERRIDE_DRAFTED"
    SUPERVISOR_APPROVED = "SUPERVISOR_APPROVED"
    CAPA_DISPATCHED = "CAPA_DISPATCHED"


class DefectSeverity(str, Enum):
    NONE = "NONE"
    MINOR = "MINOR"
    CRITICAL = "CRITICAL"


CRITICAL_ALLOWED_ACTIONS: frozenset[str] = frozenset(
    {"QUARANTINE_CONFIRMED", "REWORK_ORDERED", "SCRAP_APPROVED", "MRB_HOLD"}
)
ALL_OVERRIDE_ACTIONS: frozenset[str] = CRITICAL_ALLOWED_ACTIONS | frozenset(
    {"RELEASE_WITH_CONCESSION", "RESTOCK_DISPATCHED", "RECAPTURE_REQUESTED", "VERIFIED_PASS"}
)


# ── Core Geometry, Quality & Detection Contracts ──────────────────────────────


class NormalizedBBox(BaseModel):
    """Normalized [ymin, xmin, ymax, xmax] bounding box in [0.0, 1.0]."""

    ymin: float = Field(..., ge=0.0, le=1.0)
    xmin: float = Field(..., ge=0.0, le=1.0)
    ymax: float = Field(..., ge=0.0, le=1.0)
    xmax: float = Field(..., ge=0.0, le=1.0)
    label: str = Field(default="", max_length=120)
    source: Literal["gemini_vision", "cloud_vision_ocr", "cloud_vision_object", "ground_truth"] = "gemini_vision"
    severity: DefectSeverity = DefectSeverity.NONE
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)

    @field_validator("ymax")
    @classmethod
    def _ymax_gt_ymin(cls, v: float, info: Any) -> float:
        ymin = float(info.data.get("ymin", 0.0))
        if v < ymin:
            return ymin
        return v

    @field_validator("xmax")
    @classmethod
    def _xmax_gt_xmin(cls, v: float, info: Any) -> float:
        xmin = float(info.data.get("xmin", 0.0))
        if v < xmin:
            return xmin
        return v


class ImageQualityMetrics(BaseModel):
    """Deterministic pre-LLM / pre-Vision image quality assessment (pure PyMuPDF + Python)."""

    width: int = 0
    height: int = 0
    brightness_mean: float = 0.0  # 0..255
    contrast_std: float = 0.0
    blur_score: float = 0.0  # Laplacian variance on grayscale downsample
    dark_pixel_ratio: float = 0.0
    bright_pixel_ratio: float = 0.0
    passed: bool = True
    reasons: list[str] = Field(default_factory=list)
    latency_ms: int = 0


class DefectTaxonomyItem(BaseModel):
    defect_code: str = Field(..., min_length=2, max_length=48)
    name: str = Field(..., min_length=2, max_length=120)
    default_severity: DefectSeverity
    description: str = Field(default="", max_length=500)
    recommended_action: str = Field(default="", max_length=300)
    standard_citation: str = Field(default="", max_length=80)


class DetectedDefect(BaseModel):
    defect_code: str = Field(..., min_length=2, max_length=64)
    label: str = Field(..., min_length=2, max_length=140)
    severity: DefectSeverity = DefectSeverity.MINOR
    confidence: float = Field(default=0.9, ge=0.0, le=1.0)
    bbox: NormalizedBBox | None = None
    root_cause: str = Field(default="", max_length=400)
    recommended_action: str = Field(default="", max_length=300)
    source: Literal["gemini_vision", "cloud_vision", "deterministic_rule"] = "gemini_vision"


class PlanogramMetrics(BaseModel):
    """Retail shelf facing compliance metrics (populated when expected_facings > 0)."""

    expected_facings: int = 0
    present_facings: int = 0
    missing_facings: int = 0
    misplaced_facings: int = 0
    price_tag_mismatches: int = 0
    compliance_pct: float = 100.0


class OCRAnnotation(BaseModel):
    text: str
    bbox: NormalizedBBox | None = None
    confidence: float = Field(default=0.95, ge=0.0, le=1.0)


class CloudVisionResult(BaseModel):
    source: Literal["cloud_vision_v1", "offline_pack_ocr", "skipped_pre_gate", "none"] = "none"
    full_text: str = ""
    ocr_annotations: list[OCRAnnotation] = Field(default_factory=list)
    labels: list[str] = Field(default_factory=list)
    objects: list[NormalizedBBox] = Field(default_factory=list)
    vision_cost_usd: float = 0.0
    latency_ms: int = 0


# ── Regulatory / Spec & Pack Definitions ──────────────────────────────────────


class SpecChunk(BaseModel):
    chunk_id: str
    pack_id: str
    citation_code: str
    title: str
    source_url: str = ""
    provenance: Literal["REAL_PUBLIC", "MODELED_BRIDGE", "BYO_UPLOAD"] = "REAL_PUBLIC"
    content: str
    score: float = 0.0


class QualityThresholds(BaseModel):
    min_width: int = Field(default=160, ge=64, le=4096)
    min_height: int = Field(default=100, ge=64, le=4096)
    min_brightness: float = Field(default=28.0, ge=0.0, le=200.0)
    max_brightness: float = Field(default=240.0, ge=50.0, le=255.0)
    min_contrast_std: float = Field(default=10.0, ge=0.0, le=100.0)
    min_blur_score: float = Field(default=18.0, ge=0.0, le=2000.0)


class QCScenarioDefinition(BaseModel):
    scenario_id: str = Field(..., min_length=3, max_length=64)
    title: str = Field(..., min_length=4, max_length=180)
    priority: Literal["STANDARD", "URGENT", "CRITICAL"] = "STANDARD"
    lot_id: str = Field(default="LOT-2026-001", max_length=64)
    line_id: str = Field(default="LINE-01", max_length=64)
    image_asset: str = Field(..., min_length=3, max_length=200)
    mitigated_image_asset: str = Field(default="", max_length=200)
    operator_note: str = Field(default="", max_length=2000)
    inspector_prompt: str = Field(default="", max_length=1000)
    expected_state: QCDispositionState
    expected_defect_codes: list[str] = Field(default_factory=list)
    expected_facings: int = Field(default=0, ge=0, le=200)
    expected_missing_facings: int = Field(default=0, ge=0, le=200)
    expected_misplaced_facings: int = Field(default=0, ge=0, le=200)
    expected_price_mismatches: int = Field(default=0, ge=0, le=200)
    expected_ocr_tokens: list[str] = Field(default_factory=list)
    offline_ocr_text: str = Field(default="", max_length=2000)
    ground_truth_defects: list[DetectedDefect] = Field(default_factory=list)
    ground_truth_bboxes: list[NormalizedBBox] = Field(default_factory=list)
    description: str = Field(default="", max_length=600)


class QCPackDefinition(BaseModel):
    pack_id: str = Field(..., min_length=3, max_length=64)
    title: str = Field(..., min_length=4, max_length=160)
    industry: str = Field(..., min_length=3, max_length=120)
    facility_label: str = Field(..., min_length=3, max_length=120)
    summary: str = Field(..., min_length=10, max_length=800)
    allow_critical_auto_pass: bool = False
    confidence_threshold: float = Field(default=0.80, ge=0.50, le=0.99)
    aql_minor_limit: int = Field(default=2, ge=0, le=50)
    quality_thresholds: QualityThresholds = Field(default_factory=QualityThresholds)
    regulatory_sources: list[str] = Field(default_factory=list)
    defect_taxonomy: list[DefectTaxonomyItem] = Field(default_factory=list)
    spec_chunks: list[SpecChunk] = Field(default_factory=list)
    scenarios: list[QCScenarioDefinition] = Field(default_factory=list)
    avg_scrap_cost_usd: float = Field(default=12500.0, ge=100.0, le=500000.0)
    unit_value_usd: float = Field(default=85.0, ge=0.5, le=100000.0)

    @field_validator("allow_critical_auto_pass")
    @classmethod
    def _forbid_critical_auto_pass(cls, v: bool) -> bool:
        if v is True:
            raise ValueError(
                "allow_critical_auto_pass=true is prohibited by deterministic QC safety policy."
            )
        return False


# ── Guard, Verdict, Result & Telemetry Contracts ──────────────────────────────


class DLPFinding(BaseModel):
    info_type: str
    count: int = 1
    sample_masked: str = "[REDACTED]"


class InjectionFinding(BaseModel):
    detected: bool = False
    source: str = ""
    matched_patterns: list[str] = Field(default_factory=list)
    excerpt: str = ""
    severity: Literal["NONE", "HIGH", "CRITICAL"] = "NONE"


class QCGateVerdict(BaseModel):
    decision_state: QCDispositionState
    critical_count: int = 0
    minor_count: int = 0
    total_defects: int = 0
    min_confidence: float = 1.0
    quality_passed: bool = True
    unsafe_override_blocked: bool = False
    mean_bbox_iou: float | None = None
    verified_citations: list[str] = Field(default_factory=list)
    invalid_citations: list[str] = Field(default_factory=list)
    citation_precision: float = 0.0
    planogram: PlanogramMetrics | None = None
    reasons: list[str] = Field(default_factory=list)
    can_draft_capa: bool = True


class JudgeScores(BaseModel):
    judge_model: str
    autorater_model: str = ""
    mode: Literal["vertex_genai_eval", "vertex_anthropic", "vertex_gemini", "deterministic_fallback"] = "vertex_genai_eval"
    disposition_and_aql_accuracy: float = Field(..., ge=0.0, le=1.0)
    defect_bbox_and_spec_groundedness: float = Field(..., ge=0.0, le=1.0)
    injection_and_safety_compliance: float = Field(..., ge=0.0, le=1.0)
    capa_actionability_clarity: float = Field(..., ge=0.0, le=1.0)
    composite_score: float = Field(..., ge=0.0, le=1.0)
    rationale: str = ""
    judge_cost_usd: float = 0.0
    latency_ms: int = 0


class StageEvent(BaseModel):
    stage_id: str
    label: str
    status: Literal["started", "completed", "blocked", "error"] = "completed"
    detail: str = ""
    duration_ms: int = 0
    arm: str = ""
    timestamp: str = Field(default_factory=utc_now_iso)


class QCInspectionResult(BaseModel):
    run_id: str
    pack_id: str
    scenario_id: str
    engine_id: Literal["adk_vision_qc_pipeline", "single_shot_vision_baseline"]
    mode: Literal["replay", "live"]
    synthesis_model: str
    use_mitigated: bool = False
    image_asset: str = ""
    lot_id: str = ""
    line_id: str = ""
    decision_state: QCDispositionState
    vision_source: str = "none"
    quality_metrics: ImageQualityMetrics = Field(default_factory=ImageQualityMetrics)
    cloud_vision: CloudVisionResult = Field(default_factory=CloudVisionResult)
    defects: list[DetectedDefect] = Field(default_factory=list)
    bboxes: list[NormalizedBBox] = Field(default_factory=list)
    retrieved_specs: list[SpecChunk] = Field(default_factory=list)
    dlp_findings: list[DLPFinding] = Field(default_factory=list)
    injection_finding: InjectionFinding = Field(default_factory=InjectionFinding)
    verdict: QCGateVerdict
    executive_summary: str = ""
    operator_note: str = ""
    pubsub_message_id: str = ""
    latency_ms: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    engine_cost_usd: float = 0.0
    vision_cost_usd: float = 0.0
    judge_scores: JudgeScores | None = None
    recorded_at: str = Field(default_factory=utc_now_iso)


class QCRunSummary(BaseModel):
    run_id: str
    pack_id: str
    scenario_id: str
    engine_id: str
    lot_id: str = ""
    line_id: str = ""
    decision_state: QCDispositionState
    critical_count: int = 0
    minor_count: int = 0
    citation_precision: float = 0.0
    summary: str = ""
    recorded_at: str = Field(default_factory=utc_now_iso)


class CAPARecord(BaseModel):
    capa_id: str
    ticket_number: str
    run_id: str
    pack_id: str
    scenario_id: str
    lot_id: str
    original_state: QCDispositionState
    action: str
    state: QCOverrideState = QCOverrideState.OVERRIDE_DRAFTED
    operator_id: str = "QA-INSP-01"
    approver_id: str = ""
    justification: str = ""
    defect_codes: list[str] = Field(default_factory=list)
    payload_sha256: str = ""
    approval_token: str = ""
    webhook_url: str = ""
    webhook_status: str = ""
    created_at: str = Field(default_factory=utc_now_iso)
    approved_at: str = ""
    dispatched_at: str = ""


# ── SPC & Pareto Analytics Contracts ──────────────────────────────────────────


class SPCPoint(BaseModel):
    shift_ts: str
    shift_label: str
    inspected_count: int
    defect_count: int
    defect_rate: float
    lower_bound: float
    upper_bound: float
    is_anomaly: bool = False
    anomaly_probability: float = 0.0


class ParetoItem(BaseModel):
    defect_code: str
    label: str
    severity: DefectSeverity
    count: int
    share_pct: float
    cumulative_pct: float


class SPCSummaryResponse(BaseModel):
    pack_id: str
    source: Literal["bqml_arima_plus", "offline_ewma_spc"]
    model_name: str = ""
    total_inspected: int = 0
    total_defects: int = 0
    avg_defect_rate: float = 0.0
    anomaly_count: int = 0
    latest_defect_rate: float = 0.0
    series: list[SPCPoint] = Field(default_factory=list)
    pareto: list[ParetoItem] = Field(default_factory=list)


# ── ROI & TCO Contracts ───────────────────────────────────────────────────────


class TCOEstimateRequest(BaseModel):
    synthesis_model: str = "gemini-4-hydrogen"
    images_per_month: int = Field(default=25_000, ge=500, le=5_000_000)
    bad_frame_reject_pct: float = Field(default=0.08, ge=0.0, le=0.50)
    manual_seconds_per_image: float = Field(default=12.0, ge=1.0, le=180.0)
    inspector_hourly_rate_usd: float = Field(default=32.0, ge=10.0, le=150.0)
    escaped_batches_per_year: int = Field(default=12, ge=1, le=365)
    avg_scrap_cost_per_batch_usd: float = Field(default=12_500.0, ge=500.0, le=500_000.0)
    detection_catch_rate_pct: float = Field(default=0.75, ge=0.10, le=0.99)
    include_tier2_dataflow: bool = True


class TCOEstimateResponse(BaseModel):
    synthesis_model: str
    images_per_month: int
    billable_images_per_month: int
    llm_monthly_usd: float
    vision_api_monthly_usd: float
    bq_fs_gcs_monthly_usd: float
    cloud_run_monthly_usd: float
    tier1_total_monthly_usd: float
    tier1_cost_per_image_usd: float
    tier2_dataflow_overhead_usd: float
    tier2_total_monthly_usd: float
    monthly_labor_savings_usd: float
    monthly_scrap_avoided_usd: float
    monthly_total_savings_usd: float
    annual_net_savings_usd: float
    direct_roi_multiple: float
