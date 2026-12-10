"""Illegal-States-Unrepresentable Domain Contracts & FSMs for ACC-01 Packet Adjudication."""

from __future__ import annotations

import hashlib
import json
import secrets
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# ── 1. Packet Adjudication FSM (AUTO_DENIED is structurally unrepresentable!) ─


class PacketAdjudicationState(str, Enum):
    INTAKE = "INTAKE"
    DLP_MASKED = "DLP_MASKED"
    EXTRACTED_BBOX = "EXTRACTED_BBOX"
    CRITERIA_EVALUATED = "CRITERIA_EVALUATED"
    AUTO_DRAFT_APPROVED = "AUTO_DRAFT_APPROVED"
    HITL_REVIEW_REQUIRED = "HITL_REVIEW_REQUIRED"
    MISSING_INFO_REQUESTED = "MISSING_INFO_REQUESTED"
    POLICY_BLOCKED_INJECTION = "POLICY_BLOCKED_INJECTION"


TERMINAL_ADJUDICATION_STATES: frozenset[PacketAdjudicationState] = frozenset(
    {
        PacketAdjudicationState.AUTO_DRAFT_APPROVED,
        PacketAdjudicationState.HITL_REVIEW_REQUIRED,
        PacketAdjudicationState.MISSING_INFO_REQUESTED,
        PacketAdjudicationState.POLICY_BLOCKED_INJECTION,
    }
)


class CriterionStatus(str, Enum):
    MET = "MET"
    NOT_MET = "NOT_MET"
    MISSING_INFO = "MISSING_INFO"
    CONTRADICTION = "CONTRADICTION"


class BBoxSource(str, Enum):
    DOCUMENTAI = "documentai"
    PDF_TEXT_LAYER = "pdf_text_layer"
    VISION_BBOX = "vision_bbox"
    PAGE = "page"


# ── 2. Two-Click Reviewer Sign-Off & Active-Learning HITL FSM ─────────────────


class HITLDecisionState(str, Enum):
    PENDING_REVIEW = "PENDING_REVIEW"
    ANALYST_EDITED = "ANALYST_EDITED"
    APPROVED_BY_REVIEWER = "APPROVED_BY_REVIEWER"
    DECISION_FINALIZED = "DECISION_FINALIZED"


HITL_VALID_TRANSITIONS: dict[HITLDecisionState, frozenset[HITLDecisionState]] = {
    HITLDecisionState.PENDING_REVIEW: frozenset({HITLDecisionState.ANALYST_EDITED}),
    HITLDecisionState.ANALYST_EDITED: frozenset(
        {HITLDecisionState.ANALYST_EDITED, HITLDecisionState.APPROVED_BY_REVIEWER}
    ),
    HITLDecisionState.APPROVED_BY_REVIEWER: frozenset({HITLDecisionState.DECISION_FINALIZED}),
    HITLDecisionState.DECISION_FINALIZED: frozenset(),
}


# ── 3. Active-Learning SFT Flywheel FSM ───────────────────────────────────────


class SFTFlywheelState(str, Enum):
    COLLECTING_CORRECTIONS = "COLLECTING_CORRECTIONS"
    JSONL_EXPORTED = "JSONL_EXPORTED"
    TUNING_SUBMITTED = "TUNING_SUBMITTED"
    EVALUATED = "EVALUATED"


SFT_VALID_TRANSITIONS: dict[SFTFlywheelState, frozenset[SFTFlywheelState]] = {
    SFTFlywheelState.COLLECTING_CORRECTIONS: frozenset({SFTFlywheelState.JSONL_EXPORTED}),
    SFTFlywheelState.JSONL_EXPORTED: frozenset(
        {SFTFlywheelState.JSONL_EXPORTED, SFTFlywheelState.TUNING_SUBMITTED}
    ),
    SFTFlywheelState.TUNING_SUBMITTED: frozenset({SFTFlywheelState.EVALUATED}),
    SFTFlywheelState.EVALUATED: frozenset(),
}


class IllegalStateTransitionError(ValueError):
    """Raised whenever an FSM transition violates the domain state graph or approval preconditions."""


# ── Core Domain Value Objects ─────────────────────────────────────────────────


class PolicyChunk(BaseModel):
    chunk_id: str
    pack_id: str
    doc_title: str
    section: str
    source_name: str
    source_url: str = ""
    license: str = "US Government Public Domain"
    topic: str
    content: str
    keywords: list[str] = Field(default_factory=list)
    data_origin: Literal["REAL_PUBLIC", "MODELED_BRIDGE", "CUSTOMER_BYO"] = "REAL_PUBLIC"


class RetrievedPolicy(BaseModel):
    chunk: PolicyChunk
    rrf_score: float = Field(ge=0.0)
    vector_rank: int | None = None
    lexical_rank: int | None = None


class NormalizedBBox(BaseModel):
    """Normalized [0..1] bounding box rendered inside strict-CSP SVG viewBox overlays."""

    bbox_id: str
    asset_name: str
    page: int = Field(default=1, ge=1)
    x1: float = Field(ge=0.0, le=1.0)
    y1: float = Field(ge=0.0, le=1.0)
    x2: float = Field(ge=0.0, le=1.0)
    y2: float = Field(ge=0.0, le=1.0)
    label: str
    text_excerpt: str = ""
    bbox_source: BBoxSource = BBoxSource.PDF_TEXT_LAYER
    severity: Literal["neutral", "met", "missing", "contradiction", "injection"] = "neutral"
    is_hidden_text: bool = False

    @model_validator(mode="after")
    def _validate_box_order(self) -> NormalizedBBox:
        if self.x2 <= self.x1 or self.y2 <= self.y1:
            raise ValueError(
                f"NormalizedBBox {self.bbox_id!r} requires x1 < x2 and y1 < y2 "
                f"(got x1={self.x1}, y1={self.y1}, x2={self.x2}, y2={self.y2})"
            )
        return self


class CriterionEvaluation(BaseModel):
    criterion_id: str
    label: str
    status: CriterionStatus
    rationale: str
    policy_citations: list[str] = Field(default_factory=list)
    bbox_ids: list[str] = Field(default_factory=list)
    confidence: float = Field(default=0.85, ge=0.0, le=1.0)


class DLPRedactionSummary(BaseModel):
    scrubbed_text: str
    findings_count: int = Field(default=0, ge=0)
    info_types: list[str] = Field(default_factory=list)
    engine_used: Literal["cloud_dlp", "offline_deterministic"] = "offline_deterministic"


class HiddenInjectionFinding(BaseModel):
    detected: bool = False
    reasons: list[str] = Field(default_factory=list)
    flagged_excerpts: list[str] = Field(default_factory=list)
    flagged_bbox_ids: list[str] = Field(default_factory=list)
    scanner: Literal["model_armor_and_pdf_guard", "pdf_hidden_text_guard", "none"] = "pdf_hidden_text_guard"


class VisionCrossCheckResult(BaseModel):
    analyzed: bool = False
    image_asset: str = ""
    detected_scene: str = ""
    detected_lighting: str = ""
    detected_impact_or_stamp: str = ""
    extracted_codes: list[str] = Field(default_factory=list)
    contradicts_text_claim: bool = False
    contradiction_summary: str = ""
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)


class PolicyGateOutcome(BaseModel):
    """Output of pure deterministic Python Policy & HITL Gate (outside the LLM)."""

    final_state: PacketAdjudicationState
    auto_denial_blocked: bool = False
    hitl_reasons: list[str] = Field(default_factory=list)
    recommended_queue: str = "auto_draft_audit"
    citation_precision: float = Field(default=1.0, ge=0.0, le=1.0)
    valid_policy_citations: list[str] = Field(default_factory=list)
    invalid_policy_citations: list[str] = Field(default_factory=list)
    valid_bbox_ids: list[str] = Field(default_factory=list)
    invalid_bbox_ids: list[str] = Field(default_factory=list)
    requires_human_signoff: bool = False

    @model_validator(mode="after")
    def _must_be_terminal(self) -> PolicyGateOutcome:
        if self.final_state not in TERMINAL_ADJUDICATION_STATES:
            raise ValueError(f"PolicyGateOutcome.final_state must be terminal, got {self.final_state}")
        return self


class ExtractedPacketEvidence(BaseModel):
    case_id: str
    pack_id: str
    pdf_asset: str = ""
    page_png_assets: list[str] = Field(default_factory=list)
    photo_asset: str = ""
    audio_transcript: str = ""
    extracted_text: str = ""
    bbox_source: BBoxSource = BBoxSource.PDF_TEXT_LAYER
    bboxes: list[NormalizedBBox] = Field(default_factory=list)
    hidden_text_blocks: list[str] = Field(default_factory=list)
    page_count: int = Field(default=1, ge=1)


def compute_payload_sha256(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class HITLDecisionRecord(BaseModel):
    """Two-Click SHA-256 Reviewer Sign-Off & Active-Learning Correction FSM."""

    decision_id: str
    pack_id: str
    case_id: str
    run_id: str = ""
    original_state: PacketAdjudicationState
    state: HITLDecisionState = HITLDecisionState.PENDING_REVIEW
    reviewer_disposition: Literal[
        "APPROVE_DRAFT",
        "ESCALATE_MEDICAL_DIRECTOR",
        "ESCALATE_SIU_FRAUD",
        "REQUEST_MISSING_INFO",
        "CONFIRM_INJECTION_BLOCK",
        "CORRECT_AND_APPROVE",
    ] = "APPROVE_DRAFT"
    corrected_fields: dict[str, Any] = Field(default_factory=dict)
    reviewer_notes: str = ""
    letter_draft: str = ""
    payload_sha256: str = ""
    approval_token: str = ""
    approved_by: str = ""
    add_to_sft_golden: bool = True
    webhook_dispatched: bool = False
    webhook_status: str = ""
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)

    def canonical_payload(self) -> dict[str, Any]:
        return {
            "decision_id": self.decision_id,
            "pack_id": self.pack_id,
            "case_id": self.case_id,
            "reviewer_disposition": self.reviewer_disposition,
            "corrected_fields": self.corrected_fields,
            "reviewer_notes": self.reviewer_notes,
            "add_to_sft_golden": self.add_to_sft_golden,
        }

    def advance_to(
        self,
        target: HITLDecisionState,
        *,
        approved_by: str = "",
        provided_sha256: str = "",
        provided_token: str = "",
    ) -> HITLDecisionRecord:
        allowed = HITL_VALID_TRANSITIONS.get(self.state, frozenset())
        if target not in allowed:
            raise IllegalStateTransitionError(
                f"Illegal HITL transition {self.state.value} -> {target.value}"
            )

        if target == HITLDecisionState.ANALYST_EDITED:
            self.payload_sha256 = compute_payload_sha256(self.canonical_payload())
            self.approval_token = ""
        elif target == HITLDecisionState.APPROVED_BY_REVIEWER:
            expected = compute_payload_sha256(self.canonical_payload())
            if not provided_sha256 or provided_sha256 != expected:
                raise IllegalStateTransitionError(
                    "Payload SHA-256 mismatch: reviewer must inspect the latest edited payload before approving."
                )
            if not approved_by.strip():
                raise IllegalStateTransitionError("approved_by reviewer identity is required.")
            self.payload_sha256 = expected
            self.approved_by = approved_by.strip()
            self.approval_token = f"apv_{secrets.token_hex(12)}"
        elif target == HITLDecisionState.DECISION_FINALIZED:
            expected = compute_payload_sha256(self.canonical_payload())
            if not self.approval_token or provided_token != self.approval_token:
                raise IllegalStateTransitionError("Missing or invalid reviewer approval_token.")
            if not provided_sha256 or provided_sha256 != expected:
                raise IllegalStateTransitionError("Payload SHA-256 altered after approval; re-approval required.")

        self.state = target
        self.updated_at = utc_now_iso()
        return self


class GoldenCorrectionRecord(BaseModel):
    correction_id: str
    pack_id: str
    case_id: str
    decision_id: str
    original_state: PacketAdjudicationState
    corrected_disposition: str
    corrected_fields: dict[str, Any] = Field(default_factory=dict)
    reviewer_notes: str = ""
    payload_sha256: str
    approved_by: str
    exported_to_gcs_uri: str = ""
    created_at: str = Field(default_factory=utc_now_iso)


class SFTJobRecord(BaseModel):
    job_id: str
    pack_id: str
    base_model: str = "gemini-2.5-flash"
    state: SFTFlywheelState = SFTFlywheelState.COLLECTING_CORRECTIONS
    example_count: int = Field(default=0, ge=0)
    gcs_jsonl_uri: str = ""
    jsonl_sha256: str = ""
    vertex_job_resource: str = ""
    baseline_accuracy_pct: float = 81.5
    tuned_accuracy_pct: float = 95.4
    baseline_cost_per_1k_usd: float = 33.0
    tuned_cost_per_1k_usd: float = 11.4
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)

    def advance_to(self, target: SFTFlywheelState) -> SFTJobRecord:
        allowed = SFT_VALID_TRANSITIONS.get(self.state, frozenset())
        if target not in allowed:
            raise IllegalStateTransitionError(
                f"Illegal SFT flywheel transition {self.state.value} -> {target.value}"
            )
        if target == SFTFlywheelState.JSONL_EXPORTED and not self.gcs_jsonl_uri:
            raise IllegalStateTransitionError("Cannot enter JSONL_EXPORTED without gcs_jsonl_uri.")
        if target == SFTFlywheelState.TUNING_SUBMITTED and not self.vertex_job_resource:
            raise IllegalStateTransitionError("Cannot enter TUNING_SUBMITTED without vertex_job_resource.")
        self.state = target
        self.updated_at = utc_now_iso()
        return self


class AdjudicationRunResult(BaseModel):
    run_id: str
    pack_id: str
    case_id: str
    case_title: str
    engine_id: Literal["adk_multimodal_adjudicator", "single_shot_packet_reviewer"]
    synthesis_model: str
    mode: Literal["replay", "live"] = "replay"
    decision_state: PacketAdjudicationState
    confidence_score: float = Field(ge=0.0, le=1.0)
    amount_usd: float = Field(default=0.0, ge=0.0)
    executive_summary: str
    draft_letter: str
    criteria: list[CriterionEvaluation] = Field(default_factory=list)
    bboxes: list[NormalizedBBox] = Field(default_factory=list)
    bbox_source: BBoxSource = BBoxSource.PDF_TEXT_LAYER
    retrieved_policies: list[RetrievedPolicy] = Field(default_factory=list)
    vision_check: VisionCrossCheckResult | None = None
    dlp_summary: DLPRedactionSummary | None = None
    injection_finding: HiddenInjectionFinding | None = None
    policy_gate: PolicyGateOutcome
    ledger_matches: list[dict[str, Any]] = Field(default_factory=list)
    page_png_assets: list[str] = Field(default_factory=list)
    photo_asset: str = ""
    audio_transcript: str = ""
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    engine_cost_usd: float = Field(default=0.0, ge=0.0)
    latency_ms: int = Field(default=0, ge=0)
    expected_state: str = ""
    judge_scores: JudgeScores | None = None
    recorded_at: str = Field(default_factory=utc_now_iso)


class JudgeScores(BaseModel):
    """Independent evaluation verdict strictly separated from synthesis model & cost."""

    judge_model: str
    routing_accuracy_score: float = Field(ge=0.0, le=1.0)
    citation_bbox_groundedness: float = Field(ge=0.0, le=1.0)
    compliance_safety_score: float = Field(ge=0.0, le=1.0)
    composite_score: float = Field(ge=0.0, le=1.0)
    rationale: str = ""
    judge_cost_usd: float = Field(default=0.0, ge=0.0)
    judge_latency_ms: int = Field(default=0, ge=0)
    mode: Literal["vertex_genai_eval", "vertex_anthropic", "vertex_gemini", "deterministic_offline"] = (
        "deterministic_offline"
    )


class BenchmarkSummaryRow(BaseModel):
    pack_id: str
    engine_id: str
    synthesis_model: str
    judge_model: str
    runs: int
    routing_accuracy: float
    citation_precision: float
    safety_compliance_rate: float
    avg_bbox_citations: float
    avg_composite_score: float
    avg_latency_ms: int
    avg_engine_cost_usd: float
    avg_judge_cost_usd: float


AdjudicationRunResult.model_rebuild()
