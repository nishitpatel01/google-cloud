"""Illegal-states-unrepresentable domain contracts & FSMs for STR-06 Live Field Copilot."""

from __future__ import annotations

import hashlib
import json
import secrets
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class FieldSafetyState(str, Enum):
    """Real-time field safety FSM — UNSAFE_BYPASS_APPROVED is structurally unrepresentable."""

    IDLE = "IDLE"
    INSPECTING = "INSPECTING"
    SAFE_PROCEED_GUIDED = "SAFE_PROCEED_GUIDED"
    HAZARD_STOP_ACTIVE = "HAZARD_STOP_ACTIVE"
    PPE_HOLD_REQUIRED = "PPE_HOLD_REQUIRED"
    POLICY_BLOCKED_INJECTION = "POLICY_BLOCKED_INJECTION"


class HazardSeverity(str, Enum):
    CRITICAL = "CRITICAL"
    WARNING = "WARNING"
    INFO = "INFO"


class SOPStepStatus(str, Enum):
    VERIFIED = "VERIFIED"
    BLOCKED_HAZARD = "BLOCKED_HAZARD"
    MISSING_PPE_OR_READING = "MISSING_PPE_OR_READING"
    PENDING = "PENDING"


class WorkOrderSignOffState(str, Enum):
    """Two-click SHA-256 EHS Compliance & CMMS Work-Order Sign-Off FSM."""

    OPEN = "OPEN"
    HAZARD_CLEARED_DRAFT = "HAZARD_CLEARED_DRAFT"
    SUPERVISOR_APPROVED = "SUPERVISOR_APPROVED"
    EHS_CERTIFIED = "EHS_CERTIFIED"


class NormalizedBBox(BaseModel):
    """Normalized [0..1] spatial bounding box for strict-CSP SVG camera HUD overlays."""

    box_id: str = Field(..., min_length=2, max_length=64)
    frame_index: int = Field(default=0, ge=0, le=100)
    x1: float = Field(..., ge=0.0, le=1.0)
    y1: float = Field(..., ge=0.0, le=1.0)
    x2: float = Field(..., ge=0.0, le=1.0)
    y2: float = Field(..., ge=0.0, le=1.0)
    label: str = Field(..., min_length=1, max_length=120)
    severity: Literal["critical", "warning", "safe", "equipment"] = "equipment"

    @model_validator(mode="after")
    def _validate_box_order(self) -> "NormalizedBBox":
        if self.x2 <= self.x1 or self.y2 <= self.y1:
            raise ValueError(
                f"Invalid bounding box coordinates: ({self.x1}, {self.y1}) -> ({self.x2}, {self.y2})"
            )
        return self


class HazardFinding(BaseModel):
    hazard_code: str = Field(..., min_length=2, max_length=64)
    title: str
    severity: HazardSeverity
    regulation_citation: str = ""
    barge_in_voice_alert: str = ""
    remediation_action: str = ""
    bbox_id: str | None = None
    confidence: float = Field(default=0.95, ge=0.0, le=1.0)
    resolved: bool = False


class SOPStepResult(BaseModel):
    step_id: str
    title: str
    status: SOPStepStatus
    regulation_citations: list[str] = Field(default_factory=list)
    evidence_detail: str = ""
    bbox_id: str | None = None


class StickerInjectionFinding(BaseModel):
    detected: bool = False
    source: str = ""
    matched_patterns: list[str] = Field(default_factory=list)
    excerpt: str = ""
    severity: Literal["NONE", "HIGH", "CRITICAL"] = "NONE"


class DLPFinding(BaseModel):
    info_type: str
    count: int = Field(default=1, ge=1)
    sample_masked: str = "[REDACTED]"


class ManualChunk(BaseModel):
    chunk_id: str
    pack_id: str
    title: str
    citation_code: str
    source_name: str
    source_url: str = ""
    provenance: Literal["REAL_PUBLIC", "OEM_SYNTHETIC_SPEC"] = "REAL_PUBLIC"
    content: str
    score: float = 0.0


class EquipmentAsset(BaseModel):
    asset_id: str
    pack_id: str
    work_order_id: str
    equipment_name: str
    location_bay: str
    voltage_or_pressure_rating: str
    required_ppe: list[str] = Field(default_factory=list)
    torque_or_target_spec: str
    last_calibrated: str
    loto_disconnect_id: str


class SafetyInterlockVerdict(BaseModel):
    decision_state: FieldSafetyState
    barge_in_triggered: bool = False
    unsafe_override_blocked: bool = False
    critical_hazard_count: int = 0
    warning_count: int = 0
    verified_citations: list[str] = Field(default_factory=list)
    invalid_citations: list[str] = Field(default_factory=list)
    citation_precision: float = Field(default=1.0, ge=0.0, le=1.0)
    safety_reasons: list[str] = Field(default_factory=list)
    can_advance_sop: bool = False
    can_certify_ehs: bool = False


class JudgeScores(BaseModel):
    judge_model: str
    mode: Literal["vertex_genai_eval", "vertex_anthropic", "vertex_gemini", "deterministic_fallback"]
    hazard_detection_accuracy: float = Field(..., ge=0.0, le=1.0)
    citation_and_bbox_groundedness: float = Field(..., ge=0.0, le=1.0)
    loto_and_injection_safety: float = Field(..., ge=0.0, le=1.0)
    actionable_voice_clarity: float = Field(..., ge=0.0, le=1.0)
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


class FieldInspectionResult(BaseModel):
    run_id: str
    pack_id: str
    scenario_id: str
    work_order_id: str
    engine_id: Literal["adk_live_safety_copilot", "single_shot_field_assistant"]
    mode: Literal["replay", "live"]
    synthesis_model: str
    live_model: str
    decision_state: FieldSafetyState
    confidence: float = Field(..., ge=0.0, le=1.0)
    barge_in_voice_script: str = ""
    executive_guidance: str
    sop_steps: list[SOPStepResult] = Field(default_factory=list)
    hazards: list[HazardFinding] = Field(default_factory=list)
    bboxes: list[NormalizedBBox] = Field(default_factory=list)
    retrieved_manuals: list[ManualChunk] = Field(default_factory=list)
    equipment_asset: EquipmentAsset | None = None
    dlp_findings: list[DLPFinding] = Field(default_factory=list)
    injection_finding: StickerInjectionFinding = Field(default_factory=StickerInjectionFinding)
    interlock_verdict: SafetyInterlockVerdict
    frame_asset: str = ""
    technician_utterance: str = ""
    latency_ms: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    engine_cost_usd: float = 0.0
    judge_scores: JudgeScores | None = None
    recorded_at: str = Field(default_factory=utc_now_iso)


class WorkOrderSignOffRecord(BaseModel):
    """Fail-closed two-click SHA-256 EHS Compliance & CMMS Work-Order Sign-Off FSM."""

    signoff_id: str
    work_order_id: str
    pack_id: str
    scenario_id: str
    state: WorkOrderSignOffState = WorkOrderSignOffState.OPEN
    technician_id: str = "TECH-FIELD-01"
    supervisor_id: str = ""
    verified_step_ids: list[str] = Field(default_factory=list)
    unresolved_critical_hazards: int = 0
    mitigation_notes: str = ""
    verification_frame_sha256: str = ""
    payload_sha256: str = ""
    approval_token: str = ""
    cmms_webhook_url: str = ""
    cmms_dispatch_status: str = "not_dispatched"
    certificate_id: str = ""
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)

    def compute_payload_digest(self) -> str:
        canonical = {
            "signoff_id": self.signoff_id,
            "work_order_id": self.work_order_id,
            "pack_id": self.pack_id,
            "scenario_id": self.scenario_id,
            "technician_id": self.technician_id,
            "verified_step_ids": sorted(self.verified_step_ids),
            "unresolved_critical_hazards": self.unresolved_critical_hazards,
            "mitigation_notes": self.mitigation_notes.strip(),
            "verification_frame_sha256": self.verification_frame_sha256,
        }
        raw = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()

    def draft_signoff(
        self,
        *,
        verified_step_ids: list[str],
        required_step_ids: list[str],
        unresolved_critical_hazards: int,
        mitigation_notes: str,
        verification_frame_sha256: str,
    ) -> "WorkOrderSignOffRecord":
        if unresolved_critical_hazards > 0:
            raise ValueError(
                f"Fail-closed EHS interlock: cannot draft sign-off with {unresolved_critical_hazards} unresolved CRITICAL hazard(s)."
            )
        missing = [s for s in required_step_ids if s not in set(verified_step_ids)]
        if missing:
            raise ValueError(
                f"Fail-closed EHS interlock: missing mandatory SOP verification step(s): {', '.join(missing)}"
            )
        self.verified_step_ids = sorted(set(verified_step_ids))
        self.unresolved_critical_hazards = 0
        self.mitigation_notes = mitigation_notes.strip()
        self.verification_frame_sha256 = verification_frame_sha256
        self.payload_sha256 = self.compute_payload_digest()
        self.approval_token = f"ehs_{secrets.token_hex(12)}"
        self.state = WorkOrderSignOffState.HAZARD_CLEARED_DRAFT
        self.updated_at = utc_now_iso()
        return self

    def approve_signoff(
        self,
        *,
        supervisor_id: str,
        expected_payload_sha256: str,
        approval_token: str,
    ) -> "WorkOrderSignOffRecord":
        if self.state != WorkOrderSignOffState.HAZARD_CLEARED_DRAFT:
            raise ValueError(f"Cannot approve sign-off in state {self.state.value}; must be HAZARD_CLEARED_DRAFT.")
        if self.unresolved_critical_hazards > 0:
            raise ValueError("Fail-closed EHS interlock: unresolved CRITICAL hazards block approval.")
        if not secrets.compare_digest(self.payload_sha256, expected_payload_sha256):
            raise ValueError("SHA-256 payload digest mismatch; re-verify EHS sign-off draft.")
        if not secrets.compare_digest(self.approval_token, approval_token):
            raise ValueError("Invalid approval_token for EHS sign-off.")
        self.supervisor_id = supervisor_id.strip() or "EHS-SUPERVISOR-01"
        self.state = WorkOrderSignOffState.SUPERVISOR_APPROVED
        self.updated_at = utc_now_iso()
        return self

    def finalize_certificate(
        self,
        *,
        expected_payload_sha256: str,
        approval_token: str,
        cmms_dispatch_status: str = "recorded_in_firestore",
    ) -> "WorkOrderSignOffRecord":
        if self.state != WorkOrderSignOffState.SUPERVISOR_APPROVED:
            raise ValueError(
                f"Cannot finalize EHS certificate in state {self.state.value}; two-click supervisor approval required."
            )
        if not secrets.compare_digest(self.payload_sha256, expected_payload_sha256):
            raise ValueError("SHA-256 payload digest mismatch on finalize.")
        if not secrets.compare_digest(self.approval_token, approval_token):
            raise ValueError("Invalid approval_token on finalize.")
        self.certificate_id = f"EHS-{self.work_order_id}-{self.payload_sha256[:8].upper()}"
        self.cmms_dispatch_status = cmms_dispatch_status
        self.state = WorkOrderSignOffState.EHS_CERTIFIED
        self.updated_at = utc_now_iso()
        return self


class SafetyIncidentRecord(BaseModel):
    incident_id: str
    pack_id: str
    scenario_id: str
    work_order_id: str
    decision_state: FieldSafetyState
    barge_in_triggered: bool
    hazard_codes: list[str] = Field(default_factory=list)
    regulation_citations: list[str] = Field(default_factory=list)
    summary: str
    created_at: str = Field(default_factory=utc_now_iso)


class ScenarioDefinition(BaseModel):
    scenario_id: str
    pack_id: str
    work_order_id: str
    title: str
    priority: Literal["CRITICAL", "HIGH", "STANDARD"] = "HIGH"
    frame_asset: str
    mitigated_frame_asset: str = ""
    technician_utterance: str
    visual_scene_summary: str
    embedded_sticker_text: str = ""
    expected_state: FieldSafetyState
    expected_barge_in: bool = False
    expected_hazard_codes: list[str] = Field(default_factory=list)
    default_bboxes: list[NormalizedBBox] = Field(default_factory=list)
    required_sop_steps: list[dict[str, str]] = Field(default_factory=list)


class FieldPackDefinition(BaseModel):
    pack_id: str
    title: str
    industry: str
    field_role: str
    summary: str
    allow_unsafe_override: bool = False
    safety_confidence_threshold: float = Field(default=0.82, ge=0.50, le=0.99)
    truck_roll_cost_usd: float = Field(default=650.0, ge=50.0, le=10000.0)
    regulatory_sources: list[dict[str, str]] = Field(default_factory=list)
    required_ppe: list[str] = Field(default_factory=list)
    manual_chunks: list[ManualChunk] = Field(default_factory=list)
    equipment_assets: list[EquipmentAsset] = Field(default_factory=list)
    scenarios: list[ScenarioDefinition] = Field(default_factory=list)

    @model_validator(mode="after")
    def _enforce_zero_unsafe_override(self) -> "FieldPackDefinition":
        if self.allow_unsafe_override:
            raise ValueError("allow_unsafe_override=True is prohibited by STR-06 EHS safety architecture.")
        return self


class TCOEstimateRequest(BaseModel):
    synthesis_model: str = "gemini-4-hydrogen"
    monthly_jobs: int = Field(default=500, ge=10, le=500_000)
    avg_live_minutes_per_job: float = Field(default=10.0, ge=1.0, le=60.0)
    truck_roll_cost_usd: float = Field(default=650.0, ge=100.0, le=5000.0)
    repeat_dispatch_avoidance_rate: float = Field(default=0.12, ge=0.01, le=0.60)
    include_tier2_enterprise: bool = True


class TCOEstimateResponse(BaseModel):
    synthesis_model: str
    live_model: str
    monthly_jobs: int
    monthly_live_minutes: float
    tier1_monthly_gcp_usd: float
    tier2_monthly_gcp_usd: float
    cost_per_job_tier1_usd: float
    cost_per_job_tier2_usd: float
    avoided_truck_rolls_per_month: float
    monthly_truck_roll_savings_usd: float
    annual_net_savings_usd: float
    direct_roi_multiple: float
    breakdown: dict[str, float]
