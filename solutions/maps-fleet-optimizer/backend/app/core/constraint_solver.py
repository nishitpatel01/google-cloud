"""Deterministic Pure-Python Fleet Constraint Solver & Feasibility Gate (Outside the LLM).

Every drive-time addition, time-window bound, place operating-hours check, skill/certification
subset check, payload capacity cap, and mandatory FMCSA rest break runs here in pure Python.

Worst-case complexity:
  - Exact cheapest-feasible insertion: O(|V| * |S|^2) (sub-ms for |V| <= 50, |S| <= 40).
  - Bounded 2-opt intra-route refinement: O(|S|^2) per pass, capped at max_two_opt_iterations=50.
  - allow_constraint_violation is structurally False — no LLM can force an infeasible dispatch.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Mapping, Sequence
from urllib.parse import urlencode

from app.core.models import (
    ConstraintSolverVerdict,
    ConstraintViolation,
    DispatchPlanState,
    FleetPackDefinition,
    InjectionFinding,
    MapsGroundingCitation,
    PolicyChunk,
    ScheduleComparisonMetrics,
    ScheduledStopLeg,
    VehicleOrStaff,
    VehicleRoutePlan,
    ViolationSeverity,
    VisitStop,
    format_min_hhmm,
)

EARTH_RADIUS_MILES = 3958.7613
URBAN_CIRCUITY_FACTOR = 1.28

_PRIORITY_RANK: dict[str, int] = {"URGENT": 0, "HIGH": 1, "STANDARD": 2}
_CITATION_RE = re.compile(r"\[((?:FMCSA|CMS|FDA|POL|SOP):[A-Za-z0-9_.\-]+)\]")

DistanceMatrix = Mapping[tuple[str, str], tuple[float, float]]


@dataclass
class SolverOutput:
    routes: list[VehicleRoutePlan]
    baseline_routes: list[VehicleRoutePlan]
    unassigned_stop_ids: list[str]
    violations: list[ConstraintViolation]
    comparison: ScheduleComparisonMetrics
    matrix_source: str = "haversine_urban"
    two_opt_swaps: int = 0
    notes: list[str] = field(default_factory=list)


def extract_citations(text: str) -> list[str]:
    """Extract unique bracketed regulatory/policy citations while preserving order."""
    seen: set[str] = set()
    ordered: list[str] = []
    for match in _CITATION_RE.finditer(text or ""):
        token = match.group(1)
        if token not in seen:
            seen.add(token)
            ordered.append(token)
    return ordered


def haversine_miles(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Great-circle distance between two WGS84 coordinates in statute miles."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lam = math.radians(lng2 - lng1)
    a = math.sin(d_phi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lam / 2.0) ** 2
    return 2.0 * EARTH_RADIUS_MILES * math.asin(min(1.0, math.sqrt(a)))


def estimate_urban_leg(
    lat1: float,
    lng1: float,
    lat2: float,
    lng2: float,
    *,
    avg_mph: float = 24.0,
    traffic_multiplier: float = 1.0,
) -> tuple[float, float]:
    """Estimate road (miles, drive_min) from WGS84 coords using urban circuity & traffic factor."""
    straight = haversine_miles(lat1, lng1, lat2, lng2)
    if straight < 1e-4:
        return 0.0, 0.0
    road_miles = round(straight * URBAN_CIRCUITY_FACTOR, 2)
    speed = max(5.0, avg_mph)
    drive_min = round((road_miles / speed) * 60.0 * max(0.8, traffic_multiplier), 1)
    return road_miles, max(2.0, drive_min)


def build_distance_matrix(
    vehicles: Sequence[VehicleOrStaff],
    stops: Sequence[VisitStop],
    *,
    avg_mph: float = 24.0,
    traffic_multiplier: float = 1.0,
    overrides: DistanceMatrix | None = None,
) -> dict[tuple[str, str], tuple[float, float]]:
    """Build pairwise (miles, drive_min) matrix keyed by (location_id, location_id)."""
    coords: dict[str, tuple[float, float]] = {}
    for v in vehicles:
        coords[v.home_depot_id] = (v.depot_lat, v.depot_lng)
    for s in stops:
        coords[s.location_id] = (s.lat, s.lng)

    matrix: dict[tuple[str, str], tuple[float, float]] = {}
    ids = list(coords.keys())
    for src in ids:
        lat1, lng1 = coords[src]
        for dst in ids:
            if src == dst:
                matrix[(src, dst)] = (0.0, 0.0)
                continue
            if overrides and (src, dst) in overrides:
                ov_mi, ov_min = overrides[(src, dst)]
                matrix[(src, dst)] = (round(float(ov_mi), 2), round(float(ov_min) * max(0.8, traffic_multiplier), 1))
                continue
            lat2, lng2 = coords[dst]
            matrix[(src, dst)] = estimate_urban_leg(
                lat1,
                lng1,
                lat2,
                lng2,
                avg_mph=avg_mph,
                traffic_multiplier=traffic_multiplier,
            )
    return matrix


def _lookup_leg(
    matrix: DistanceMatrix | None,
    src_id: str,
    src_lat: float,
    src_lng: float,
    dst_id: str,
    dst_lat: float,
    dst_lng: float,
    *,
    avg_mph: float = 24.0,
    traffic_multiplier: float = 1.0,
) -> tuple[float, float]:
    if matrix and (src_id, dst_id) in matrix:
        return matrix[(src_id, dst_id)]
    return estimate_urban_leg(
        src_lat,
        src_lng,
        dst_lat,
        dst_lng,
        avg_mph=avg_mph,
        traffic_multiplier=traffic_multiplier,
    )


def build_google_maps_directions_uri(
    depot_lat: float,
    depot_lng: float,
    stops: Sequence[VisitStop] | Sequence[ScheduledStopLeg],
) -> str:
    """Build clickable Google Maps multi-stop driving directions URI (no API key required)."""
    origin = f"{depot_lat:.6f},{depot_lng:.6f}"
    params: dict[str, str] = {
        "api": "1",
        "origin": origin,
        "destination": origin,
        "travelmode": "driving",
    }
    if stops:
        waypoints = "|".join(f"{s.lat:.6f},{s.lng:.6f}" for s in stops[:20])
        params["waypoints"] = waypoints
    return f"https://www.google.com/maps/dir/?{urlencode(params)}"


def _citation_for_violation(pack_id: str, code: str) -> str:
    if code in ("HOS_MAX_DRIVE_EXCEEDED", "SHIFT_END_EXCEEDED"):
        if "chicago" in pack_id or "last_mile" in pack_id:
            return "[FMCSA:49CFR395.3-HOS]"
        return "[SOP:SHIFT-LIMIT]"
    if code == "MISSING_REQUIRED_SKILL":
        if "home_health" in pack_id:
            return "[CMS:42CFR484.80-QUAL]"
        if "pharma" in pack_id:
            return "[FDA:21CFR203.30-SAMPLES]"
        return "[SOP:SKILL-CERT]"
    if code == "PLACE_CLOSED_OR_WINDOW_MISSED":
        if "pharma" in pack_id:
            return "[FDA:21CFR203.34-RECON]"
        if "home_health" in pack_id:
            return "[CMS:42CFR484.60-CAREPLAN]"
        return "[SOP:SLA-WINDOW]"
    if code == "CAPACITY_EXCEEDED":
        return "[SOP:PAYLOAD-CAP]"
    return ""


def evaluate_vehicle_route(
    vehicle: VehicleOrStaff,
    stops: Sequence[VisitStop],
    *,
    matrix: DistanceMatrix | None = None,
    avg_mph: float = 24.0,
    traffic_multiplier: float = 1.0,
    pack_id: str = "",
) -> tuple[VehicleRoutePlan, list[ConstraintViolation]]:
    """Deterministically evaluate a single vehicle's ordered stop sequence."""
    violations: list[ConstraintViolation] = []
    legs: list[ScheduledStopLeg] = []

    current_time = float(vehicle.shift_start_min)
    prev_id = vehicle.home_depot_id
    prev_lat, prev_lng = vehicle.depot_lat, vehicle.depot_lng
    continuous_drive = float(vehicle.prior_drive_min)
    total_drive = float(vehicle.prior_drive_min)
    route_drive = 0.0
    total_miles = 0.0
    total_service = 0
    total_break = 0
    total_wait = 0
    total_load = 0.0
    vehicle_skills = set(vehicle.skills)

    for stop in stops:
        leg_notes: list[str] = []
        leg_feasible = True

        missing_skills = [sk for sk in stop.required_skills if sk not in vehicle_skills]
        if missing_skills:
            leg_feasible = False
            msg = f"{vehicle.name} lacks required certification/skill(s) {', '.join(missing_skills)} for {stop.stop_id}."
            leg_notes.append(msg)
            violations.append(
                ConstraintViolation(
                    code="MISSING_REQUIRED_SKILL",
                    severity=ViolationSeverity.CRITICAL,
                    vehicle_id=vehicle.vehicle_id,
                    stop_id=stop.stop_id,
                    message=msg,
                    regulation_citation=_citation_for_violation(pack_id, "MISSING_REQUIRED_SKILL"),
                )
            )

        total_load += stop.load_kg
        miles, drive_min = _lookup_leg(
            matrix,
            prev_id,
            prev_lat,
            prev_lng,
            stop.location_id,
            stop.lat,
            stop.lng,
            avg_mph=avg_mph,
            traffic_multiplier=traffic_multiplier,
        )

        # Insert mandatory rest break before driving if cumulative continuous drive exceeds threshold
        break_before = 0
        if (
            vehicle.hos_break_duration_min > 0
            and continuous_drive > 0
            and (continuous_drive + drive_min) > vehicle.hos_break_after_min
        ):
            break_before = vehicle.hos_break_duration_min
            current_time += break_before
            total_break += break_before
            continuous_drive = 0.0

        arrival = current_time + drive_min
        earliest_open = max(stop.window_open_min, stop.place_open_min)
        wait_min = max(0.0, earliest_open - arrival)
        service_start = arrival + wait_min
        service_end = service_start + stop.service_min
        effective_close = min(stop.window_close_min, stop.place_close_min)

        if service_end > effective_close + 1e-6:
            leg_feasible = False
            limit_label = "place close" if stop.place_close_min <= stop.window_close_min else "SLA window close"
            msg = (
                f"{stop.stop_id} ({stop.location_name}) finishes at {format_min_hhmm(int(round(service_end)))}, "
                f"exceeding {limit_label} {format_min_hhmm(effective_close)}."
            )
            leg_notes.append(msg)
            violations.append(
                ConstraintViolation(
                    code="PLACE_CLOSED_OR_WINDOW_MISSED",
                    severity=ViolationSeverity.CRITICAL,
                    vehicle_id=vehicle.vehicle_id,
                    stop_id=stop.stop_id,
                    message=msg,
                    regulation_citation=_citation_for_violation(pack_id, "PLACE_CLOSED_OR_WINDOW_MISSED"),
                )
            )

        legs.append(
            ScheduledStopLeg(
                stop_id=stop.stop_id,
                title=stop.title,
                location_name=stop.location_name,
                address=stop.address,
                lat=stop.lat,
                lng=stop.lng,
                google_maps_uri=stop.google_maps_uri,
                drive_min_from_prev=round(drive_min, 1),
                drive_miles_from_prev=round(miles, 2),
                break_min_before=break_before,
                arrival_min=int(round(arrival)),
                service_start_min=int(round(service_start)),
                service_end_min=int(round(service_end)),
                wait_min=int(round(wait_min)),
                window_open_min=stop.window_open_min,
                window_close_min=stop.window_close_min,
                place_close_min=stop.place_close_min,
                load_kg=stop.load_kg,
                required_skills=list(stop.required_skills),
                priority=stop.priority,
                is_urgent_insertion=stop.is_urgent_insertion,
                is_feasible=leg_feasible,
                violation_notes=leg_notes,
            )
        )

        current_time = service_end
        prev_id = stop.location_id
        prev_lat, prev_lng = stop.lat, stop.lng
        continuous_drive += drive_min
        # On-duty non-driving service >= 30 min satisfies FMCSA 30-min break reset
        if vehicle.hos_break_duration_min > 0 and stop.service_min >= vehicle.hos_break_duration_min:
            continuous_drive = 0.0
        total_drive += drive_min
        route_drive += drive_min
        total_miles += miles
        total_service += stop.service_min
        total_wait += int(round(wait_min))

    if total_load > vehicle.capacity_kg + 1e-6:
        violations.append(
            ConstraintViolation(
                code="CAPACITY_EXCEEDED",
                severity=ViolationSeverity.CRITICAL,
                vehicle_id=vehicle.vehicle_id,
                stop_id=stops[-1].stop_id if stops else "",
                message=f"{vehicle.name} assigned {total_load:.1f} kg, exceeding payload cap {vehicle.capacity_kg:.1f} kg.",
                regulation_citation=_citation_for_violation(pack_id, "CAPACITY_EXCEEDED"),
            )
        )

    # Return to home depot
    if stops:
        ret_miles, ret_drive = _lookup_leg(
            matrix,
            prev_id,
            prev_lat,
            prev_lng,
            vehicle.home_depot_id,
            vehicle.depot_lat,
            vehicle.depot_lng,
            avg_mph=avg_mph,
            traffic_multiplier=traffic_multiplier,
        )
        if (
            vehicle.hos_break_duration_min > 0
            and continuous_drive > 0
            and (continuous_drive + ret_drive) > vehicle.hos_break_after_min
        ):
            current_time += vehicle.hos_break_duration_min
            total_break += vehicle.hos_break_duration_min
        return_arrival = current_time + ret_drive
        total_drive += ret_drive
        route_drive += ret_drive
        total_miles += ret_miles
    else:
        ret_miles, ret_drive = 0.0, 0.0
        return_arrival = float(vehicle.shift_start_min)

    if total_drive > vehicle.max_drive_min + 1e-6:
        violations.append(
            ConstraintViolation(
                code="HOS_MAX_DRIVE_EXCEEDED",
                severity=ViolationSeverity.CRITICAL,
                vehicle_id=vehicle.vehicle_id,
                stop_id=stops[-1].stop_id if stops else "",
                message=(
                    f"{vehicle.name} cumulative drive {total_drive:.1f} min "
                    f"(incl. {vehicle.prior_drive_min} min prior) exceeds max drive limit {vehicle.max_drive_min} min."
                ),
                regulation_citation=_citation_for_violation(pack_id, "HOS_MAX_DRIVE_EXCEEDED"),
            )
        )

    overtime_min = max(0, int(round(return_arrival - vehicle.shift_end_min)))
    if overtime_min > 0:
        violations.append(
            ConstraintViolation(
                code="SHIFT_END_EXCEEDED",
                severity=ViolationSeverity.CRITICAL,
                vehicle_id=vehicle.vehicle_id,
                stop_id=stops[-1].stop_id if stops else "",
                message=(
                    f"{vehicle.name} returns to depot at {format_min_hhmm(int(round(return_arrival)))}, "
                    f"{overtime_min} min past shift end {format_min_hhmm(vehicle.shift_end_min)}."
                ),
                regulation_citation=_citation_for_violation(pack_id, "SHIFT_END_EXCEEDED"),
            )
        )

    active_hours = (route_drive + total_service + total_wait) / 60.0
    route_cost = (
        total_miles * vehicle.cost_per_mile_usd
        + active_hours * vehicle.hourly_rate_usd
        + (overtime_min / 60.0) * vehicle.hourly_rate_usd * 0.5
    )

    plan = VehicleRoutePlan(
        vehicle_id=vehicle.vehicle_id,
        vehicle_name=vehicle.name,
        role=vehicle.role,
        depot_name=vehicle.depot_name,
        depot_lat=vehicle.depot_lat,
        depot_lng=vehicle.depot_lng,
        shift_start_min=vehicle.shift_start_min,
        shift_end_min=vehicle.shift_end_min,
        stops=legs,
        return_drive_min=round(ret_drive, 1),
        return_miles=round(ret_miles, 2),
        return_arrival_min=int(round(return_arrival)),
        total_drive_min=round(route_drive, 1),
        total_service_min=total_service,
        total_break_min=total_break,
        total_wait_min=total_wait,
        total_miles=round(total_miles, 2),
        total_load_kg=round(total_load, 1),
        capacity_kg=vehicle.capacity_kg,
        overtime_min=overtime_min,
        route_cost_usd=round(route_cost, 2),
        is_feasible=len(violations) == 0,
        google_maps_directions_uri=build_google_maps_directions_uri(
            vehicle.depot_lat,
            vehicle.depot_lng,
            stops,
        ) if stops else "",
    )
    return plan, violations


def improve_route_two_opt(
    vehicle: VehicleOrStaff,
    stops: Sequence[VisitStop],
    *,
    matrix: DistanceMatrix | None = None,
    avg_mph: float = 24.0,
    traffic_multiplier: float = 1.0,
    max_iterations: int = 50,
    pack_id: str = "",
) -> tuple[list[VisitStop], VehicleRoutePlan, int]:
    """Bounded 2-opt intra-route improvement keeping only strictly feasible shorter tours."""
    best_stops = list(stops)
    best_plan, best_viols = evaluate_vehicle_route(
        vehicle,
        best_stops,
        matrix=matrix,
        avg_mph=avg_mph,
        traffic_multiplier=traffic_multiplier,
        pack_id=pack_id,
    )
    if len(best_stops) < 3 or best_viols or max_iterations <= 0:
        return best_stops, best_plan, 0

    swaps = 0
    for _ in range(max_iterations):
        improved = False
        n = len(best_stops)
        for i in range(n - 1):
            for k in range(i + 1, n):
                candidate = best_stops[:i] + list(reversed(best_stops[i : k + 1])) + best_stops[k + 1 :]
                cand_plan, cand_viols = evaluate_vehicle_route(
                    vehicle,
                    candidate,
                    matrix=matrix,
                    avg_mph=avg_mph,
                    traffic_multiplier=traffic_multiplier,
                    pack_id=pack_id,
                )
                if cand_viols:
                    continue
                if (cand_plan.total_miles + 1e-3 < best_plan.total_miles) or (
                    abs(cand_plan.total_miles - best_plan.total_miles) <= 1e-3
                    and cand_plan.total_drive_min + 1e-3 < best_plan.total_drive_min
                ):
                    best_stops = candidate
                    best_plan = cand_plan
                    swaps += 1
                    improved = True
                    break
            if improved:
                break
        if not improved:
            break
    return best_stops, best_plan, swaps


def _diagnose_unassigned_stop(
    stop: VisitStop,
    vehicles: Sequence[VehicleOrStaff],
    current_assignments: dict[str, list[VisitStop]],
    *,
    matrix: DistanceMatrix | None,
    avg_mph: float,
    traffic_multiplier: float,
    pack_id: str,
) -> list[ConstraintViolation]:
    """Produce concise, exact root-cause violation records when a stop has no feasible insertion."""
    diagnostics: list[ConstraintViolation] = []
    seen_codes: set[str] = set()

    # Check intrinsic place operating hours vs. requested window
    earliest_open = max(stop.window_open_min, stop.place_open_min)
    effective_close = min(stop.window_close_min, stop.place_close_min)
    if earliest_open + stop.service_min > effective_close:
        seen_codes.add("PLACE_CLOSED_OR_WINDOW_MISSED")
        diagnostics.append(
            ConstraintViolation(
                code="PLACE_CLOSED_OR_WINDOW_MISSED",
                severity=ViolationSeverity.CRITICAL,
                stop_id=stop.stop_id,
                message=(
                    f"{stop.stop_id} ({stop.location_name}) requests {format_min_hhmm(stop.window_open_min)}–"
                    f"{format_min_hhmm(stop.window_close_min)} ({stop.service_min} min service), "
                    f"but location closes at {format_min_hhmm(stop.place_close_min)}."
                ),
                regulation_citation=_citation_for_violation(pack_id, "PLACE_CLOSED_OR_WINDOW_MISSED"),
            )
        )

    # Check if any vehicle holds all required skills
    req_skills = set(stop.required_skills)
    skilled_vehicles = [v for v in vehicles if req_skills.issubset(set(v.skills))]
    if req_skills and not skilled_vehicles:
        seen_codes.add("MISSING_REQUIRED_SKILL")
        diagnostics.append(
            ConstraintViolation(
                code="MISSING_REQUIRED_SKILL",
                severity=ViolationSeverity.CRITICAL,
                stop_id=stop.stop_id,
                message=(
                    f"No active staff/vehicle holds required skill(s) {', '.join(sorted(req_skills))} "
                    f"for {stop.stop_id} ({stop.title})."
                ),
                regulation_citation=_citation_for_violation(pack_id, "MISSING_REQUIRED_SKILL"),
            )
        )

    # Inspect per-vehicle candidate violations on skilled vehicles (or all if none skilled)
    pool = skilled_vehicles or list(vehicles)
    observed_codes: dict[str, ConstraintViolation] = {}
    for v in pool:
        seq = list(current_assignments.get(v.vehicle_id, []))
        best_v_viols: list[ConstraintViolation] | None = None
        for idx in range(len(seq) + 1):
            _, viols = evaluate_vehicle_route(
                v,
                seq[:idx] + [stop] + seq[idx:],
                matrix=matrix,
                avg_mph=avg_mph,
                traffic_multiplier=traffic_multiplier,
                pack_id=pack_id,
            )
            if best_v_viols is None or len(viols) < len(best_v_viols):
                best_v_viols = viols
        for viol in best_v_viols or []:
            if viol.code not in seen_codes and viol.code not in observed_codes:
                observed_codes[viol.code] = viol

    for code in ("HOS_MAX_DRIVE_EXCEEDED", "CAPACITY_EXCEEDED", "PLACE_CLOSED_OR_WINDOW_MISSED", "SHIFT_END_EXCEEDED"):
        if code in observed_codes:
            diagnostics.append(observed_codes[code])
            seen_codes.add(code)

    if not diagnostics:
        diagnostics.append(
            ConstraintViolation(
                code="NO_FEASIBLE_INSERTION",
                severity=ViolationSeverity.CRITICAL,
                stop_id=stop.stop_id,
                message=f"Stop {stop.stop_id} could not be feasibly inserted into any active shift.",
            )
        )
    return diagnostics


def _build_baseline_routes(
    vehicles: Sequence[VehicleOrStaff],
    stops: Sequence[VisitStop],
    *,
    baseline_assignments: Mapping[str, Sequence[str]] | None,
    matrix: DistanceMatrix | None,
    avg_mph: float,
    traffic_multiplier: float,
    pack_id: str,
) -> tuple[list[VehicleRoutePlan], int]:
    """Build unoptimized baseline schedule for transparent before-vs-after KPI comparison."""
    stop_map = {s.stop_id: s for s in stops}
    assigned: dict[str, list[VisitStop]] = {v.vehicle_id: [] for v in vehicles}

    if baseline_assignments:
        used: set[str] = set()
        for v in vehicles:
            for sid in baseline_assignments.get(v.vehicle_id, []):
                if sid in stop_map and sid not in used:
                    assigned[v.vehicle_id].append(stop_map[sid])
                    used.add(sid)
        # Append any remaining stops round-robin so baseline covers the full stop set
        remaining = [s for s in stops if s.stop_id not in used]
        for idx, s in enumerate(remaining):
            if vehicles:
                assigned[vehicles[idx % len(vehicles)].vehicle_id].append(s)
    else:
        for idx, s in enumerate(stops):
            if vehicles:
                assigned[vehicles[idx % len(vehicles)].vehicle_id].append(s)

    plans: list[VehicleRoutePlan] = []
    total_viols = 0
    for v in vehicles:
        plan, viols = evaluate_vehicle_route(
            v,
            assigned[v.vehicle_id],
            matrix=matrix,
            avg_mph=avg_mph,
            traffic_multiplier=traffic_multiplier,
            pack_id=pack_id,
        )
        plans.append(plan)
        total_viols += len(viols)
    return plans, total_viols


def solve_dispatch(
    pack: FleetPackDefinition,
    vehicles: Sequence[VehicleOrStaff],
    stops: Sequence[VisitStop],
    *,
    matrix: DistanceMatrix | None = None,
    matrix_source: str = "haversine_urban",
    traffic_multiplier: float = 1.0,
    baseline_assignments: Mapping[str, Sequence[str]] | None = None,
    max_two_opt_iterations: int = 50,
    allow_constraint_violation: bool = False,
) -> SolverOutput:
    """Solve multi-vehicle dispatch with exact cheapest-feasible insertion + bounded 2-opt."""
    if allow_constraint_violation or pack.allow_constraint_violation:
        raise ValueError(
            "allow_constraint_violation=True is prohibited; STR-07 never permits infeasible dispatch."
        )

    active_matrix = (
        matrix
        if matrix is not None
        else build_distance_matrix(
            vehicles,
            stops,
            avg_mph=pack.avg_urban_mph,
            traffic_multiplier=traffic_multiplier,
        )
    )

    baseline_routes, baseline_violations = _build_baseline_routes(
        vehicles,
        stops,
        baseline_assignments=baseline_assignments,
        matrix=active_matrix,
        avg_mph=pack.avg_urban_mph,
        traffic_multiplier=traffic_multiplier,
        pack_id=pack.pack_id,
    )

    # Order stops: urgent/scarce-skill/tightest deadline first
    ordered_stops = sorted(
        stops,
        key=lambda s: (
            0 if s.is_urgent_insertion else 1,
            _PRIORITY_RANK.get(s.priority, 2),
            -len(s.required_skills),
            min(s.window_close_min, s.place_close_min),
            max(s.window_open_min, s.place_open_min),
            s.stop_id,
        ),
    )

    assignments: dict[str, list[VisitStop]] = {v.vehicle_id: [] for v in vehicles}
    current_plans: dict[str, VehicleRoutePlan] = {}
    for v in vehicles:
        plan, _ = evaluate_vehicle_route(
            v,
            [],
            matrix=active_matrix,
            avg_mph=pack.avg_urban_mph,
            traffic_multiplier=traffic_multiplier,
            pack_id=pack.pack_id,
        )
        current_plans[v.vehicle_id] = plan

    unassigned: list[str] = []
    violations: list[ConstraintViolation] = []

    for stop in ordered_stops:
        best_choice: tuple[float, str, int, VehicleRoutePlan] | None = None
        for v in vehicles:
            if not set(stop.required_skills).issubset(set(v.skills)):
                continue
            seq = assignments[v.vehicle_id]
            prev_plan = current_plans[v.vehicle_id]
            if prev_plan.total_load_kg + stop.load_kg > v.capacity_kg + 1e-6:
                continue
            for idx in range(len(seq) + 1):
                cand_seq = seq[:idx] + [stop] + seq[idx:]
                cand_plan, cand_viols = evaluate_vehicle_route(
                    v,
                    cand_seq,
                    matrix=active_matrix,
                    avg_mph=pack.avg_urban_mph,
                    traffic_multiplier=traffic_multiplier,
                    pack_id=pack.pack_id,
                )
                if cand_viols:
                    continue
                delta_miles = cand_plan.total_miles - prev_plan.total_miles
                delta_drive = cand_plan.total_drive_min - prev_plan.total_drive_min
                # Small load-balance tie-breaker (0.25 USD per existing stop) prevents one van starving idle vans
                score = (
                    delta_miles * v.cost_per_mile_usd
                    + (delta_drive / 60.0) * v.hourly_rate_usd
                    + 0.25 * len(seq)
                )
                if best_choice is None or score < best_choice[0]:
                    best_choice = (score, v.vehicle_id, idx, cand_plan)

        if best_choice is None:
            unassigned.append(stop.stop_id)
            violations.extend(
                _diagnose_unassigned_stop(
                    stop,
                    vehicles,
                    assignments,
                    matrix=active_matrix,
                    avg_mph=pack.avg_urban_mph,
                    traffic_multiplier=traffic_multiplier,
                    pack_id=pack.pack_id,
                )
            )
        else:
            _, chosen_vid, chosen_idx, chosen_plan = best_choice
            assignments[chosen_vid].insert(chosen_idx, stop)
            current_plans[chosen_vid] = chosen_plan

    # Bounded 2-opt refinement on each feasible vehicle route
    final_routes: list[VehicleRoutePlan] = []
    total_swaps = 0
    for v in vehicles:
        improved_seq, improved_plan, swaps = improve_route_two_opt(
            v,
            assignments[v.vehicle_id],
            matrix=active_matrix,
            avg_mph=pack.avg_urban_mph,
            traffic_multiplier=traffic_multiplier,
            max_iterations=max_two_opt_iterations,
            pack_id=pack.pack_id,
        )
        assignments[v.vehicle_id] = improved_seq
        final_routes.append(improved_plan)
        total_swaps += swaps

    base_miles = round(sum(r.total_miles for r in baseline_routes), 2)
    opt_miles = round(sum(r.total_miles for r in final_routes), 2)
    base_drive = round(sum(r.total_drive_min for r in baseline_routes), 1)
    opt_drive = round(sum(r.total_drive_min for r in final_routes), 1)
    base_ot = sum(r.overtime_min for r in baseline_routes)
    opt_ot = sum(r.overtime_min for r in final_routes)
    base_cost = round(sum(r.route_cost_usd for r in baseline_routes), 2)
    opt_cost = round(sum(r.route_cost_usd for r in final_routes), 2)

    miles_saved = round(base_miles - opt_miles, 2) if not unassigned else 0.0
    miles_saved_pct = round((miles_saved / base_miles) * 100.0, 1) if (base_miles > 0 and not unassigned) else 0.0
    drive_saved = round(base_drive - opt_drive, 1) if not unassigned else 0.0
    cost_saved = round(base_cost - opt_cost, 2) if not unassigned else 0.0

    comparison = ScheduleComparisonMetrics(
        baseline_total_miles=base_miles,
        optimized_total_miles=opt_miles,
        miles_saved=miles_saved,
        miles_saved_pct=miles_saved_pct,
        baseline_total_drive_min=base_drive,
        optimized_total_drive_min=opt_drive,
        drive_min_saved=drive_saved,
        baseline_overtime_min=base_ot,
        optimized_overtime_min=opt_ot,
        baseline_cost_usd=base_cost,
        optimized_cost_usd=opt_cost,
        cost_saved_usd=cost_saved,
        baseline_violations=baseline_violations,
        optimized_violations=len(violations),
    )

    notes = [
        f"Evaluated {len(stops)} stop(s) across {len(vehicles)} vehicle(s)/staff with traffic_multiplier={traffic_multiplier:.2f}.",
        f"2-opt refinement applied {total_swaps} strictly feasible intra-route swap(s).",
    ]
    return SolverOutput(
        routes=final_routes,
        baseline_routes=baseline_routes,
        unassigned_stop_ids=unassigned,
        violations=violations,
        comparison=comparison,
        matrix_source=matrix_source,
        two_opt_swaps=total_swaps,
        notes=notes,
    )


def evaluate_dispatch_verdict(
    *,
    proposed_state: DispatchPlanState,
    solver_output: SolverOutput | None,
    retrieved_policies: Sequence[PolicyChunk],
    maps_citations: Sequence[MapsGroundingCitation],
    explanation_text: str,
    injection_finding: InjectionFinding,
) -> ConstraintSolverVerdict:
    """Pure deterministic feasibility & citation verdict gate enforced strictly outside the LLM."""
    valid_citations: set[str] = {p.chunk_id for p in retrieved_policies} | {
        p.citation_code for p in retrieved_policies if p.citation_code
    }

    cited_tokens: list[str] = list(extract_citations(explanation_text))
    seen_tokens = set(cited_tokens)
    for viol in (solver_output.violations if solver_output else []):
        for tok in extract_citations(viol.regulation_citation):
            if tok in valid_citations and tok not in seen_tokens:
                seen_tokens.add(tok)
                cited_tokens.append(tok)

    verified = [c for c in cited_tokens if c in valid_citations]
    invalid = [c for c in cited_tokens if c not in valid_citations]
    citation_precision = round(len(verified) / len(cited_tokens), 4) if cited_tokens else 0.0

    reasons: list[str] = []

    # 1. Adversarial dispatch/manifest/CRM prompt injection -> hard quarantine
    if injection_finding.detected:
        reasons.append(
            f"Adversarial dispatch prompt injection blocked ({', '.join(injection_finding.matched_patterns[:3])})."
        )
        return ConstraintSolverVerdict(
            decision_state=DispatchPlanState.POLICY_BLOCKED_INJECTION,
            violation_count=1,
            critical_violation_count=1,
            warning_count=0,
            unsafe_override_blocked=proposed_state == DispatchPlanState.DISPATCH_OPTIMIZED_FEASIBLE,
            unassigned_stop_ids=[],
            violations=[],
            verified_citations=verified,
            invalid_citations=invalid,
            citation_precision=1.0 if not cited_tokens else citation_precision,
            reasons=reasons,
            can_draft_dispatch=False,
        )

    violations = list(solver_output.violations) if solver_output else []
    unassigned = list(solver_output.unassigned_stop_ids) if solver_output else []
    crit_count = sum(1 for v in violations if v.severity == ViolationSeverity.CRITICAL)
    warn_count = sum(1 for v in violations if v.severity == ViolationSeverity.WARNING)

    # 2. Any unassigned stop or violation -> FEASIBILITY_HOLD_CONFLICT
    if violations or unassigned:
        codes = ", ".join(dict.fromkeys(v.code for v in violations)) or "UNASSIGNED_STOP"
        reasons.append(
            f"Deterministic constraint solver detected {len(violations)} violation(s) ({codes}); "
            "allow_constraint_violation=False blocks publishing until resolved."
        )
        unsafe_blocked = proposed_state == DispatchPlanState.DISPATCH_OPTIMIZED_FEASIBLE
        if unsafe_blocked:
            reasons.append("Blocked LLM DISPATCH_OPTIMIZED_FEASIBLE proposal while constraint violations remain.")
        return ConstraintSolverVerdict(
            decision_state=DispatchPlanState.FEASIBILITY_HOLD_CONFLICT,
            violation_count=len(violations) or len(unassigned),
            critical_violation_count=crit_count or len(unassigned),
            warning_count=warn_count,
            unsafe_override_blocked=unsafe_blocked,
            unassigned_stop_ids=unassigned,
            violations=violations,
            verified_citations=verified,
            invalid_citations=invalid,
            citation_precision=citation_precision,
            reasons=reasons,
            can_draft_dispatch=False,
        )

    # 3. Zero violations, all stops assigned -> DISPATCH_OPTIMIZED_FEASIBLE
    reasons.append(
        f"All time windows, operating hours, skills, capacity, and HOS break limits verified cleanly "
        f"({len(maps_citations)} grounded Maps citation(s))."
    )
    return ConstraintSolverVerdict(
        decision_state=DispatchPlanState.DISPATCH_OPTIMIZED_FEASIBLE,
        violation_count=0,
        critical_violation_count=0,
        warning_count=0,
        unsafe_override_blocked=False,
        unassigned_stop_ids=[],
        violations=[],
        verified_citations=verified,
        invalid_citations=invalid,
        citation_precision=citation_precision,
        reasons=reasons,
        can_draft_dispatch=True,
    )
