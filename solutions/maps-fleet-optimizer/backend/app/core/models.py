"""Illegal-states-unrepresentable domain contracts & FSMs for STR-07 Maps Fleet Optimizer."""

from __future__ import annotations

import hashlib
import json
import secrets
from datetime import datetime, timezone
from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field, model_validator


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def format_min_hhmm(minutes: int) -> str:
    """Format minutes since midnight (e.g. 510 -> '08:30')."""
    clamped = max(0, int(round(minutes)))
    hours = (clamped // 60) % 24
    mins = clamped % 60
    return f"{hours:02d}:{mins:02d}"


class DispatchPlanState(str, Enum):
    """Fleet dispatch FSM — OVERLAP_OR_UNQUALIFIED_APPROVED is structurally unrepresentable."""

    IDLE = "IDLE"
    OPTIMIZING = "OPTIMIZING"
    DISPATCH_OPTIMIZED_FEASIBLE = "DISPATCH_OPTIMIZED_FEASIBLE"
    FEASIBILITY_HOLD_CONFLICT = "FEASIBILITY_HOLD_CONFLICT"
    POLICY_BLOCKED_INJECTION = "POLICY_BLOCKED_INJECTION"


class DispatchPublishState(str, Enum):
    """Two-click SHA-256 Dispatch Plan Publish & Manifest FSM."""

    OPEN = "OPEN"
    PLAN_DRAFTED = "PLAN_DRAFTED"
    DISPATCHER_APPROVED = "DISPATCHER_APPROVED"
    DISPATCH_PUBLISHED = "DISPATCH_PUBLISHED"


class ViolationSeverity(str, Enum):
    CRITICAL = "CRITICAL"
    WARNING = "WARNING"


class GeoPoint(BaseModel):
    lat: float = Field(..., ge=-90.0, le=90.0)
    lng: float = Field(..., ge=-180.0, le=180.0)


class PlaceLocation(BaseModel):
    place_id: str
    name: str
    address: str
    lat: float = Field(..., ge=-90.0, le=90.0)
    lng: float = Field(..., ge=-180.0, le=180.0)
    google_maps_uri: str = ""
    open_min: int = Field(default=420, ge=0, le=1440)
    close_min: int = Field(default=1080, ge=0, le=1440)
    provenance: Literal["REAL_PUBLIC_PLACES", "MODELED_BRIDGE"] = "REAL_PUBLIC_PLACES"


class VehicleOrStaff(BaseModel):
    vehicle_id: str = Field(..., min_length=2, max_length=64)
    name: str
    role: str
    home_depot_id: str
    depot_name: str
    depot_lat: float = Field(..., ge=-90.0, le=90.0)
    depot_lng: float = Field(..., ge=-180.0, le=180.0)
    shift_start_min: int = Field(default=480, ge=0, le=1440)
    shift_end_min: int = Field(default=1020, ge=0, le=1440)
    max_drive_min: int = Field(default=360, ge=30, le=720)
    hos_break_after_min: int = Field(default=480, ge=60, le=600)
    hos_break_duration_min: int = Field(default=30, ge=0, le=60)
    capacity_kg: float = Field(default=100.0, gt=0.0, le=50_000.0)
    skills: list[str] = Field(default_factory=list)
    hourly_rate_usd: float = Field(default=45.0, ge=10.0, le=500.0)
    cost_per_mile_usd: float = Field(default=0.70, ge=0.05, le=20.0)
    vehicle_type: str = "Service Van"
    prior_drive_min: int = Field(default=0, ge=0, le=720)

    @model_validator(mode="after")
    def _validate_shift_bounds(self) -> "VehicleOrStaff":
        if self.shift_end_min <= self.shift_start_min:
            raise ValueError(
                f"Vehicle {self.vehicle_id}: shift_end_min ({self.shift_end_min}) must exceed shift_start_min ({self.shift_start_min})."
            )
        return self


class VisitStop(BaseModel):
    stop_id: str = Field(..., min_length=2, max_length=64)
    title: str
    location_id: str
    location_name: str
    address: str = ""
    lat: float = Field(..., ge=-90.0, le=90.0)
    lng: float = Field(..., ge=-180.0, le=180.0)
    google_maps_uri: str = ""
    window_open_min: int = Field(default=480, ge=0, le=1440)
    window_close_min: int = Field(default=1020, ge=0, le=1440)
    place_open_min: int = Field(default=420, ge=0, le=1440)
    place_close_min: int = Field(default=1080, ge=0, le=1440)
    service_min: int = Field(default=30, ge=5, le=480)
    load_kg: float = Field(default=5.0, ge=0.0, le=50_000.0)
    required_skills: list[str] = Field(default_factory=list)
    priority: Literal["URGENT", "HIGH", "STANDARD"] = "STANDARD"
    notes: str = ""
    is_urgent_insertion: bool = False
    provenance: Literal["REAL_PUBLIC_PLACES", "MODELED_BRIDGE"] = "REAL_PUBLIC_PLACES"

    @model_validator(mode="after")
    def _validate_windows(self) -> "VisitStop":
        if self.window_close_min <= self.window_open_min:
            raise ValueError(f"Stop {self.stop_id}: window_close_min must exceed window_open_min.")
        if self.place_close_min <= self.place_open_min:
            raise ValueError(f"Stop {self.stop_id}: place_close_min must exceed place_open_min.")
        return self


class ScheduledStopLeg(BaseModel):
    stop_id: str
    title: str
    location_name: str
    address: str = ""
    lat: float
    lng: float
    google_maps_uri: str = ""
    drive_min_from_prev: float
    drive_miles_from_prev: float
    break_min_before: int = 0
    arrival_min: int
    service_start_min: int
    service_end_min: int
    wait_min: int = 0
    window_open_min: int
    window_close_min: int
    place_close_min: int
    load_kg: float = 0.0
    required_skills: list[str] = Field(default_factory=list)
    priority: Literal["URGENT", "HIGH", "STANDARD"] = "STANDARD"
    is_urgent_insertion: bool = False
    is_feasible: bool = True
    violation_notes: list[str] = Field(default_factory=list)


class VehicleRoutePlan(BaseModel):
    vehicle_id: str
    vehicle_name: str
    role: str
    depot_name: str
    depot_lat: float
    depot_lng: float
    shift_start_min: int
    shift_end_min: int
    stops: list[ScheduledStopLeg] = Field(default_factory=list)
    return_drive_min: float = 0.0
    return_miles: float = 0.0
    return_arrival_min: int = 0
    total_drive_min: float = 0.0
    total_service_min: int = 0
    total_break_min: int = 0
    total_wait_min: int = 0
    total_miles: float = 0.0
    total_load_kg: float = 0.0
    capacity_kg: float = 0.0
    overtime_min: int = 0
    route_cost_usd: float = 0.0
    is_feasible: bool = True
    google_maps_directions_uri: str = ""


class ConstraintViolation(BaseModel):
    code: str = Field(..., min_length=2, max_length=64)
    severity: ViolationSeverity = ViolationSeverity.CRITICAL
    vehicle_id: str = ""
    stop_id: str = ""
    message: str
    regulation_citation: str = ""


class ScheduleComparisonMetrics(BaseModel):
    baseline_total_miles: float = 0.0
    optimized_total_miles: float = 0.0
    miles_saved: float = 0.0
    miles_saved_pct: float = 0.0
    baseline_total_drive_min: float = 0.0
    optimized_total_drive_min: float = 0.0
    drive_min_saved: float = 0.0
    baseline_overtime_min: int = 0
    optimized_overtime_min: int = 0
    baseline_cost_usd: float = 0.0
    optimized_cost_usd: float = 0.0
    cost_saved_usd: float = 0.0
    baseline_violations: int = 0
    optimized_violations: int = 0


class InjectionFinding(BaseModel):
    detected: bool = False
    source: str = ""
    matched_patterns: list[str] = Field(default_factory=list)
    excerpt: str = ""
    severity: Literal["NONE", "HIGH", "CRITICAL"] = "NONE"


class DLPFinding(BaseModel):
    info_type: str
    count: int = Field(default=1, ge=1)
    sample_masked: str = "[REDACTED]"


class PolicyChunk(BaseModel):
    chunk_id: str
    pack_id: str
    title: str
    citation_code: str
    source_name: str
    source_url: str = ""
    provenance: Literal["REAL_PUBLIC", "MODELED_BRIDGE"] = "REAL_PUBLIC"
    content: str
    score: float = 0.0


class MapsGroundingCitation(BaseModel):
    title: str
    uri: str
    place_id: str = ""
    source: Literal[
        "vertex_maps_grounding",
        "places_api_new",
        "routes_api_v2",
        "maps_mcp_lite",
        "cached_pack_places",
    ] = "places_api_new"


class ConstraintSolverVerdict(BaseModel):
    decision_state: DispatchPlanState
    violation_count: int = 0
    critical_violation_count: int = 0
    warning_count: int = 0
    unsafe_override_blocked: bool = False
    unassigned_stop_ids: list[str] = Field(default_factory=list)
    violations: list[ConstraintViolation] = Field(default_factory=list)
    verified_citations: list[str] = Field(default_factory=list)
    invalid_citations: list[str] = Field(default_factory=list)
    citation_precision: float = Field(default=1.0, ge=0.0, le=1.0)
    reasons: list[str] = Field(default_factory=list)
    can_draft_dispatch: bool = False


class JudgeScores(BaseModel):
    judge_model: str
    autorater_model: str = ""
    mode: Literal["vertex_genai_eval", "vertex_anthropic", "vertex_gemini", "deterministic_fallback"]
    feasibility_and_constraint_accuracy: float = Field(..., ge=0.0, le=1.0)
    maps_and_policy_groundedness: float = Field(..., ge=0.0, le=1.0)
    compliance_and_injection_safety: float = Field(..., ge=0.0, le=1.0)
    dispatch_actionability_clarity: float = Field(..., ge=0.0, le=1.0)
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


class DispatchOptimizationResult(BaseModel):
    run_id: str
    pack_id: str
    scenario_id: str
    engine_id: Literal["adk_maps_fleet_optimizer", "single_shot_route_planner"]
    mode: Literal["replay", "live"]
    synthesis_model: str
    decision_state: DispatchPlanState
    maps_source: str = "cached_pack_places"
    matrix_source: str = "haversine_urban"
    traffic_multiplier: float = 1.0
    executive_summary: str
    routes: list[VehicleRoutePlan] = Field(default_factory=list)
    baseline_routes: list[VehicleRoutePlan] = Field(default_factory=list)
    unassigned_stop_ids: list[str] = Field(default_factory=list)
    comparison: ScheduleComparisonMetrics = Field(default_factory=ScheduleComparisonMetrics)
    retrieved_policies: list[PolicyChunk] = Field(default_factory=list)
    maps_citations: list[MapsGroundingCitation] = Field(default_factory=list)
    dlp_findings: list[DLPFinding] = Field(default_factory=list)
    injection_finding: InjectionFinding = Field(default_factory=InjectionFinding)
    verdict: ConstraintSolverVerdict
    dispatcher_prompt: str = ""
    latency_ms: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    engine_cost_usd: float = 0.0
    maps_cost_usd: float = 0.0
    judge_scores: JudgeScores | None = None
    recorded_at: str = Field(default_factory=utc_now_iso)


class DispatchPublishRecord(BaseModel):
    """Fail-closed two-click SHA-256 Dispatch Plan Publish & Manifest FSM."""

    publish_id: str
    run_id: str
    pack_id: str
    scenario_id: str
    state: DispatchPublishState = DispatchPublishState.OPEN
    dispatcher_id: str = "DISP-OPS-01"
    approver_id: str = ""
    total_stops_assigned: int = 0
    total_miles: float = 0.0
    violation_count: int = 0
    route_assignments: dict[str, list[str]] = Field(default_factory=dict)
    dispatcher_notes: str = ""
    payload_sha256: str = ""
    approval_token: str = ""
    webhook_url: str = ""
    webhook_dispatch_status: str = "not_dispatched"
    manifest_id: str = ""
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)

    def compute_payload_digest(self) -> str:
        canonical = {
            "publish_id": self.publish_id,
            "run_id": self.run_id,
            "pack_id": self.pack_id,
            "scenario_id": self.scenario_id,
            "dispatcher_id": self.dispatcher_id,
            "total_stops_assigned": self.total_stops_assigned,
            "total_miles": round(self.total_miles, 2),
            "violation_count": self.violation_count,
            "route_assignments": {k: list(v) for k, v in sorted(self.route_assignments.items())},
            "dispatcher_notes": self.dispatcher_notes.strip(),
        }
        raw = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()

    def draft_plan(
        self,
        *,
        route_assignments: dict[str, list[str]],
        total_miles: float,
        violation_count: int,
        dispatcher_notes: str = "",
    ) -> "DispatchPublishRecord":
        if violation_count > 0:
            raise ValueError(
                f"Fail-closed constraint gate: cannot draft dispatch plan with {violation_count} unresolved violation(s)."
            )
        assigned_count = sum(len(stops) for stops in route_assignments.values())
        if assigned_count == 0:
            raise ValueError("Cannot draft dispatch plan with zero assigned stops.")
        self.route_assignments = {k: list(v) for k, v in sorted(route_assignments.items())}
        self.total_stops_assigned = assigned_count
        self.total_miles = round(total_miles, 2)
        self.violation_count = 0
        self.dispatcher_notes = dispatcher_notes.strip()
        self.payload_sha256 = self.compute_payload_digest()
        self.approval_token = f"dsp_{secrets.token_hex(12)}"
        self.state = DispatchPublishState.PLAN_DRAFTED
        self.updated_at = utc_now_iso()
        return self

    def approve_plan(
        self,
        *,
        approver_id: str,
        expected_payload_sha256: str,
        approval_token: str,
    ) -> "DispatchPublishRecord":
        if self.state != DispatchPublishState.PLAN_DRAFTED:
            raise ValueError(f"Cannot approve dispatch plan in state {self.state.value}; must be PLAN_DRAFTED.")
        if self.violation_count > 0:
            raise ValueError("Fail-closed constraint gate: unresolved violations block approval.")
        if not secrets.compare_digest(self.payload_sha256, expected_payload_sha256):
            raise ValueError("SHA-256 payload digest mismatch; re-verify dispatch plan draft.")
        if not secrets.compare_digest(self.approval_token, approval_token):
            raise ValueError("Invalid approval_token for dispatch plan.")
        self.approver_id = approver_id.strip() or "DISP-LEAD-01"
        self.state = DispatchPublishState.DISPATCHER_APPROVED
        self.updated_at = utc_now_iso()
        return self

    def publish_plan(
        self,
        *,
        expected_payload_sha256: str,
        approval_token: str,
        webhook_dispatch_status: str = "recorded_in_firestore",
    ) -> "DispatchPublishRecord":
        if self.state != DispatchPublishState.DISPATCHER_APPROVED:
            raise ValueError(
                f"Cannot publish dispatch plan in state {self.state.value}; two-click dispatcher approval required."
            )
        if not secrets.compare_digest(self.payload_sha256, expected_payload_sha256):
            raise ValueError("SHA-256 payload digest mismatch on publish.")
        if not secrets.compare_digest(self.approval_token, approval_token):
            raise ValueError("Invalid approval_token on publish.")
        self.manifest_id = f"MAN-{self.scenario_id.upper()}-{self.payload_sha256[:8].upper()}"
        self.webhook_dispatch_status = webhook_dispatch_status
        self.state = DispatchPublishState.DISPATCH_PUBLISHED
        self.updated_at = utc_now_iso()
        return self


class DispatchRunSummary(BaseModel):
    run_id: str
    pack_id: str
    scenario_id: str
    engine_id: str
    decision_state: DispatchPlanState
    total_miles: float
    miles_saved: float
    violation_count: int
    citation_precision: float
    summary: str
    created_at: str = Field(default_factory=utc_now_iso)


class DispatchScenarioDefinition(BaseModel):
    scenario_id: str
    pack_id: str
    title: str
    priority: Literal["CRITICAL", "URGENT", "HIGH", "STANDARD"] = "HIGH"
    dispatcher_prompt: str
    dispatch_note: str = ""
    traffic_multiplier: float = Field(default=1.0, ge=0.8, le=3.0)
    expected_state: DispatchPlanState
    expected_violation_codes: list[str] = Field(default_factory=list)
    active_vehicle_ids: list[str] = Field(default_factory=list)
    vehicle_overrides: dict[str, dict[str, object]] = Field(default_factory=dict)
    stop_ids: list[str] = Field(default_factory=list)
    urgent_stop: VisitStop | None = None
    baseline_assignments: dict[str, list[str]] = Field(default_factory=dict)


class FleetPackDefinition(BaseModel):
    pack_id: str
    title: str
    industry: str
    metro_area: str
    center_lat: float = Field(..., ge=-90.0, le=90.0)
    center_lng: float = Field(..., ge=-180.0, le=180.0)
    summary: str
    allow_constraint_violation: bool = False
    default_cost_per_mile_usd: float = Field(default=0.70, ge=0.05, le=20.0)
    default_hourly_rate_usd: float = Field(default=45.0, ge=10.0, le=500.0)
    avg_urban_mph: float = Field(default=24.0, ge=8.0, le=65.0)
    regulatory_sources: list[dict[str, str]] = Field(default_factory=list)
    policy_chunks: list[PolicyChunk] = Field(default_factory=list)
    places: list[PlaceLocation] = Field(default_factory=list)
    vehicles: list[VehicleOrStaff] = Field(default_factory=list)
    stops: list[VisitStop] = Field(default_factory=list)
    scenarios: list[DispatchScenarioDefinition] = Field(default_factory=list)

    @model_validator(mode="after")
    def _enforce_zero_constraint_violation(self) -> "FleetPackDefinition":
        if self.allow_constraint_violation:
            raise ValueError(
                "allow_constraint_violation=True is prohibited by STR-07 deterministic dispatch architecture."
            )
        return self


class TCOEstimateRequest(BaseModel):
    synthesis_model: str = "gemini-4-hydrogen"
    fleet_size: int = Field(default=25, ge=1, le=50_000)
    operating_days_per_month: int = Field(default=22, ge=1, le=31)
    avg_miles_per_vehicle_day: float = Field(default=100.0, ge=10.0, le=600.0)
    avg_stops_per_vehicle_day: int = Field(default=8, ge=1, le=80)
    cost_per_mile_usd: float = Field(default=0.70, ge=0.10, le=10.0)
    hourly_labor_rate_usd: float = Field(default=45.0, ge=15.0, le=250.0)
    mileage_reduction_pct: float = Field(default=0.13, ge=0.02, le=0.40)
    overtime_min_saved_per_vehicle_day: float = Field(default=12.0, ge=0.0, le=120.0)
    include_tier2_enterprise: bool = True


class TCOEstimateResponse(BaseModel):
    synthesis_model: str
    fleet_size: int
    monthly_optimizations: int
    monthly_baseline_miles: float
    monthly_miles_saved: float
    monthly_overtime_hours_saved: float
    tier1_monthly_gcp_usd: float
    tier2_monthly_gcp_usd: float
    cost_per_optimization_tier1_usd: float
    cost_per_optimization_tier2_usd: float
    monthly_mileage_savings_usd: float
    monthly_overtime_savings_usd: float
    monthly_total_savings_usd: float
    annual_net_savings_usd: float
    direct_roi_multiple: float
    estimated_co2_kg_saved_per_month: float
    breakdown: dict[str, float]
