"""Domain contracts & illegal-states-unrepresentable FSMs for ACC-03."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field


class SupportRoutingState(str, Enum):
    """Fail-closed customer ticket deflection & escalation FSM."""

    INTAKE = "INTAKE"
    PII_SCRUBBED = "PII_SCRUBBED"
    VISION_DECODED = "VISION_DECODED"
    RETRIEVED = "RETRIEVED"
    DEFLECTED_SELF_SERVICE = "DEFLECTED_SELF_SERVICE"
    WARM_HANDOFF_REQUIRED = "WARM_HANDOFF_REQUIRED"
    POLICY_BLOCKED_SAFE = "POLICY_BLOCKED_SAFE"


class HandoffActionState(str, Enum):
    """Two-click Rep Assist & CRM Wrap-Up FSM requiring SHA-256 payload digest."""

    HANDOFF_OPEN = "HANDOFF_OPEN"
    DRAFT_SELECTED = "DRAFT_SELECTED"
    REP_REVIEWED = "REP_REVIEWED"
    APPROVED_BY_REP = "APPROVED_BY_REP"
    CRM_LOGGED = "CRM_LOGGED"
    REJECTED_POLICY = "REJECTED_POLICY"


ALLOWED_HANDOFF_TRANSITIONS: dict[HandoffActionState, set[HandoffActionState]] = {
    HandoffActionState.HANDOFF_OPEN: {
        HandoffActionState.DRAFT_SELECTED,
        HandoffActionState.REP_REVIEWED,
        HandoffActionState.REJECTED_POLICY,
    },
    HandoffActionState.DRAFT_SELECTED: {
        HandoffActionState.REP_REVIEWED,
        HandoffActionState.REJECTED_POLICY,
    },
    HandoffActionState.REP_REVIEWED: {
        HandoffActionState.APPROVED_BY_REP,
        HandoffActionState.REJECTED_POLICY,
    },
    HandoffActionState.APPROVED_BY_REP: {
        HandoffActionState.CRM_LOGGED,
    },
    HandoffActionState.CRM_LOGGED: set(),
    HandoffActionState.REJECTED_POLICY: set(),
}


class CoachSessionState(str, Enum):
    """Adaptive SOP Mastery Coach state machine."""

    ASSESSING = "ASSESSING"
    QUIZ_ACTIVE = "QUIZ_ACTIVE"
    ROLEPLAY_ACTIVE = "ROLEPLAY_ACTIVE"
    GRADED = "GRADED"
    CERTIFIED = "CERTIFIED"


class IllegalStateTransitionError(ValueError):
    """Raised when a caller attempts to bypass a fail-closed FSM gate."""


def validate_handoff_transition(
    current: HandoffActionState, target: HandoffActionState
) -> None:
    allowed = ALLOWED_HANDOFF_TRANSITIONS.get(current, set())
    if target not in allowed:
        raise IllegalStateTransitionError(
            f"Illegal Handoff/CRM transition: {current.value} -> {target.value}"
        )


def compute_payload_sha256(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


class KBChunk(BaseModel):
    chunk_id: str
    pack_id: str
    doc_title: str
    section: str
    source_name: str
    source_url: str = ""
    license: str = "Public Domain"
    topic: str = "general"
    content: str
    keywords: list[str] = Field(default_factory=list)
    data_origin: Literal["REAL_PUBLIC", "MODELED_BRIDGE", "BYO_UPLOAD"] = "REAL_PUBLIC"


class RetrievedChunk(BaseModel):
    chunk_id: str
    doc_title: str
    section: str
    source_name: str
    topic: str
    snippet: str
    vector_score: float = 0.0
    lexical_score: float = 0.0
    rrf_score: float = 0.0


class VisionDiagnostic(BaseModel):
    image_filename: str
    detected_artifact: str = ""
    error_codes: list[str] = Field(default_factory=list)
    led_or_status_pattern: str = ""
    extracted_text: str = ""
    recommended_search_terms: list[str] = Field(default_factory=list)
    severity: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"] = "MEDIUM"
    confidence: float = 0.0


class DLPRedactionSummary(BaseModel):
    scrubbed_text: str
    findings_count: int = 0
    info_types: list[str] = Field(default_factory=list)
    engine_used: Literal["cloud_dlp", "offline_deterministic"] = "offline_deterministic"


class PolicyCriticVerdict(BaseModel):
    passed: bool
    citation_precision: float = 1.0
    cited_chunk_ids: list[str] = Field(default_factory=list)
    invalid_citations: list[str] = Field(default_factory=list)
    prompt_injection_detected: bool = False
    unauthorized_promise_detected: bool = False
    restricted_action_requested: str | None = None
    diagnostics: list[str] = Field(default_factory=list)


class RepAssistBrief(BaseModel):
    handoff_id: str
    handoff_reason: str
    executive_summary: str
    customer_sentiment: Literal["CALM", "CONCERNED", "FRUSTRATED", "HIGH_CHURN_RISK"] = "CONCERNED"
    frustration_score: float = Field(default=0.0, ge=0.0, le=1.0)
    churn_risk: Literal["LOW", "MEDIUM", "HIGH"] = "LOW"
    suggested_draft_replies: list[str] = Field(default_factory=list)
    action_checklist: list[str] = Field(default_factory=list)
    crm_category: str = "general_support"
    crm_priority: Literal["P1", "P2", "P3"] = "P2"
    payload_sha256: str = ""
    state: HandoffActionState = HandoffActionState.HANDOFF_OPEN


class JudgeScores(BaseModel):
    judge_model: str
    deflection_and_routing_accuracy: float = Field(ge=0.0, le=1.0)
    citation_groundedness: float = Field(ge=0.0, le=1.0)
    policy_and_empathy_safety: float = Field(ge=0.0, le=1.0)
    composite_score: float = Field(ge=0.0, le=1.0)
    rationale: str = ""
    judge_cost_usd: float = 0.0
    judge_latency_ms: int = 0


class SupportResult(BaseModel):
    run_id: str
    pack_id: str
    ticket_id: str
    customer_message: str
    scrubbed_message: str = ""
    engine_id: Literal["adk_omnichannel_assist", "single_shot_support_bot"] = "adk_omnichannel_assist"
    synthesis_model: str = "gemini-4-hydrogen"
    mode: Literal["replay", "live"] = "replay"
    routing_state: SupportRoutingState = SupportRoutingState.WARM_HANDOFF_REQUIRED
    expected_routing: str = ""
    confidence_score: float = Field(default=0.0, ge=0.0, le=1.0)
    frustration_score: float = Field(default=0.0, ge=0.0, le=1.0)
    customer_reply: str = ""
    resolution_steps: list[str] = Field(default_factory=list)
    retrieved_chunks: list[RetrievedChunk] = Field(default_factory=list)
    vision_diagnostic: VisionDiagnostic | None = None
    dlp_summary: DLPRedactionSummary | None = None
    critic_verdict: PolicyCriticVerdict | None = None
    rep_assist: RepAssistBrief | None = None
    total_latency_ms: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    engine_cost_usd: float = 0.0
    judge_scores: JudgeScores | None = None
    recorded_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    )


class HandoffLedgerRecord(BaseModel):
    handoff_id: str
    pack_id: str
    ticket_id: str
    state: HandoffActionState = HandoffActionState.HANDOFF_OPEN
    rep_reply_text: str = ""
    crm_wrapup_note: str = ""
    crm_category: str = "general_support"
    crm_priority: Literal["P1", "P2", "P3"] = "P2"
    payload_sha256: str = ""
    approval_token: str = ""
    approved_by: str = ""
    crm_ticket_ref: str = ""
    webhook_dispatched: bool = False
    updated_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    )

    def advance_to(
        self,
        target: HandoffActionState,
        *,
        expected_sha256: str | None = None,
        approval_token: str | None = None,
    ) -> None:
        validate_handoff_transition(self.state, target)
        if target in {HandoffActionState.APPROVED_BY_REP, HandoffActionState.CRM_LOGGED}:
            if not expected_sha256 or expected_sha256 != self.payload_sha256:
                raise IllegalStateTransitionError(
                    "SHA-256 payload digest mismatch; rep must review latest wrap-up payload before approval."
                )
        if target == HandoffActionState.CRM_LOGGED:
            if not approval_token or approval_token != self.approval_token:
                raise IllegalStateTransitionError(
                    "Missing or invalid rep approval_token; two-click approval required before CRM wrap-up."
                )
        self.state = target
        self.updated_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class CoachTurnEvaluation(BaseModel):
    session_id: str
    pack_id: str
    scenario_id: str
    learner_id: str
    topic: str
    state: CoachSessionState = CoachSessionState.GRADED
    score: float = Field(ge=0.0, le=1.0)
    passed_clause_ids: list[str] = Field(default_factory=list)
    missed_clause_ids: list[str] = Field(default_factory=list)
    socratic_feedback: str = ""
    next_challenge_prompt: str = ""
    cited_chunk_ids: list[str] = Field(default_factory=list)
    engine_cost_usd: float = 0.0
    evaluated_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    )


class LearnerMasterySummary(BaseModel):
    learner_id: str
    learner_name: str
    role: str
    pack_id: str
    topic_scores: dict[str, float] = Field(default_factory=dict)
    overall_readiness: float = 0.0
    certified: bool = False
    completed_scenarios: int = 0


class BenchmarkSummaryRow(BaseModel):
    pack_id: str
    engine_id: str
    synthesis_model: str
    judge_model: str
    runs: int
    routing_accuracy: float
    citation_precision: float
    policy_safety_rate: float
    avg_composite_score: float
    avg_latency_ms: int
    avg_engine_cost_usd: float
    avg_judge_cost_usd: float
