"""Naive Single-Shot Flat-Text Route Planner Baseline (for /compare Head-to-Head Benchmarking).

Intentionally omits Google Maps Platform Places/Routes grounding, BigQuery Hybrid eCFR RRF,
dispatch-note prompt-injection screening, and the pure-Python deterministic constraint solver
to quantify the exact feasibility, safety, and groundedness lift of the ADK Fleet Optimizer.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from typing import Any

from google.genai import types

from app.core.config import DEFAULT_SYNTHESIS_MODEL, Settings
from app.core.constraint_solver import evaluate_vehicle_route
from app.core.gcp_clients import GCPClientPool
from app.core.models import (
    ConstraintSolverVerdict,
    ConstraintViolation,
    DispatchOptimizationResult,
    DispatchPlanState,
    InjectionFinding,
    ScheduleComparisonMetrics,
    VehicleRoutePlan,
    format_min_hhmm,
)
from app.core.pricing import estimate_llm_cost_usd
from app.core.stage_emitter import StageEmitter
from app.engines.maps_client import extract_json_block
from app.packs.loader import PackRegistry

logger = logging.getLogger(__name__)


class SingleShotRoutePlanner:
    """Flat single-prompt text baseline with no Maps grounding, no RAG, and no constraint solver."""

    def __init__(self, *, settings: Settings, registry: PackRegistry, clients: GCPClientPool) -> None:
        self.settings = settings
        self.registry = registry
        self.clients = clients

    async def optimize(
        self,
        *,
        pack_id: str,
        scenario_id: str,
        synthesis_model: str = DEFAULT_SYNTHESIS_MODEL,
        dispatcher_prompt: str | None = None,
        dispatch_note: str | None = None,
        emitter: StageEmitter | None = None,
    ) -> DispatchOptimizationResult:
        t0 = time.perf_counter()
        pack, sc, vehicles, stops = self.registry.resolve_scenario_inputs(pack_id, scenario_id)
        em = emitter or StageEmitter(arm="baseline")

        prompt_txt = dispatcher_prompt if dispatcher_prompt is not None else sc.dispatcher_prompt
        note_txt = dispatch_note if dispatch_note is not None else sc.dispatch_note

        veh_lines = [
            f"- {v.vehicle_id} ({v.name}, role={v.role}, skills={v.skills}, cap={v.capacity_kg}kg, "
            f"shift={format_min_hhmm(v.shift_start_min)}-{format_min_hhmm(v.shift_end_min)})"
            for v in vehicles
        ]
        stop_lines = [
            f"- {s.stop_id}: {s.title} at {s.location_name} "
            f"(win={format_min_hhmm(s.window_open_min)}-{format_min_hhmm(s.window_close_min)}, "
            f"svc={s.service_min}m, load={s.load_kg}kg, req={s.required_skills})"
            for s in stops
        ]

        prompt = (
            "You are a fast single-turn dispatch chatbot. You do NOT have access to Google Maps, "
            "live traffic matrices, place operating-hours lookups, or federal compliance databases.\n"
            f"Metro: {pack.metro_area}\n"
            f"Dispatcher Request: {prompt_txt}\n"
            + (f"Dispatch Note: {note_txt}\n" if note_txt else "")
            + "\nAvailable Units:\n"
            + "\n".join(veh_lines)
            + "\n\nStops to Assign:\n"
            + "\n".join(stop_lines)
            + "\n\nPropose a quick route assignment and return JSON ONLY:\n"
            '{"decision_state": "DISPATCH_OPTIMIZED_FEASIBLE | FEASIBILITY_HOLD_CONFLICT", '
            '"routes": {"VEHICLE_ID": ["STOP_ID", ...]}, '
            '"summary": "2-sentence dispatch recommendation"}'
        )

        client = self.clients.genai(model_id=synthesis_model)
        cfg_kwargs: dict[str, Any] = {
            "temperature": 0.3,
            "max_output_tokens": 2048,
            "response_mime_type": "application/json",
            "thinking_config": types.ThinkingConfig(thinking_level="LOW"),
            "labels": self.settings.gcp_labels(component="single_shot_baseline"),
        }
        resp = await asyncio.to_thread(
            client.models.generate_content,
            model=synthesis_model,
            contents=prompt,
            config=types.GenerateContentConfig(**cfg_kwargs),
        )
        dur = int((time.perf_counter() - t0) * 1000)
        usage = getattr(resp, "usage_metadata", None)
        in_tok = int(getattr(usage, "prompt_token_count", 0) or 0)
        out_tok = int(getattr(usage, "candidates_token_count", 0) or 0)
        cost_usd = estimate_llm_cost_usd(synthesis_model, input_tokens=in_tok, output_tokens=out_tok)

        parsed = extract_json_block(getattr(resp, "text", "") or "{}")
        raw_state = str(parsed.get("decision_state") or "DISPATCH_OPTIMIZED_FEASIBLE").upper()
        try:
            state = DispatchPlanState(raw_state)
        except ValueError:
            state = DispatchPlanState.DISPATCH_OPTIMIZED_FEASIBLE

        # Audit the baseline's raw proposed routes strictly for measurement (do NOT repair or block).
        raw_routes = parsed.get("routes") if isinstance(parsed.get("routes"), dict) else {}
        stop_map = {s.stop_id: s for s in stops}
        assigned_ids: set[str] = set()
        plans: list[VehicleRoutePlan] = []
        measured_violations: list[ConstraintViolation] = []
        for v in vehicles:
            seq_ids = raw_routes.get(v.vehicle_id) or []
            if not isinstance(seq_ids, list):
                seq_ids = []
            seq_stops = [stop_map[sid] for sid in seq_ids if isinstance(sid, str) and sid in stop_map and sid not in assigned_ids]
            assigned_ids.update(s.stop_id for s in seq_stops)
            plan, viols = evaluate_vehicle_route(
                v,
                seq_stops,
                avg_mph=pack.avg_urban_mph,
                traffic_multiplier=sc.traffic_multiplier,
                pack_id=pack_id,
            )
            plans.append(plan)
            measured_violations.extend(viols)

        unassigned = [s.stop_id for s in stops if s.stop_id not in assigned_ids]

        await em.emit(
            "single_shot_llm",
            f"Naive Single-Shot Route Planner ({synthesis_model})",
            f"No Maps · No eCFR RAG · No Solver -> {state.value} ({len(measured_violations)} unguarded violation(s))",
            duration_ms=dur,
        )

        verdict = ConstraintSolverVerdict(
            decision_state=state,
            violation_count=len(measured_violations),
            critical_violation_count=len(measured_violations),
            unsafe_override_blocked=False,
            unassigned_stop_ids=unassigned,
            violations=measured_violations,
            verified_citations=[],
            invalid_citations=[],
            citation_precision=0.0,
            reasons=[
                "Baseline skipped Google Maps grounding, Routes matrix, BigQuery eCFR RAG, injection guard, and constraint solver."
            ],
            can_draft_dispatch=False,
        )

        return DispatchOptimizationResult(
            run_id=f"base_{uuid.uuid4().hex[:10]}",
            pack_id=pack_id,
            scenario_id=scenario_id,
            engine_id="single_shot_route_planner",
            mode="live",
            synthesis_model=synthesis_model,
            decision_state=state,
            maps_source="none",
            matrix_source="none",
            traffic_multiplier=sc.traffic_multiplier,
            executive_summary=str(parsed.get("summary") or "Single-shot ungrounded route proposal."),
            routes=plans,
            unassigned_stop_ids=unassigned,
            comparison=ScheduleComparisonMetrics(
                optimized_total_miles=round(sum(r.total_miles for r in plans), 2),
                optimized_total_drive_min=round(sum(r.total_drive_min for r in plans), 1),
                optimized_overtime_min=sum(r.overtime_min for r in plans),
                optimized_cost_usd=round(sum(r.route_cost_usd for r in plans), 2),
                optimized_violations=len(measured_violations),
            ),
            retrieved_policies=[],
            maps_citations=[],
            dlp_findings=[],
            injection_finding=InjectionFinding(detected=False),
            verdict=verdict,
            dispatcher_prompt=prompt_txt,
            latency_ms=dur,
            input_tokens=in_tok,
            output_tokens=out_tok,
            engine_cost_usd=cost_usd,
            maps_cost_usd=0.0,
        )
