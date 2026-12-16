"""Google ADK 2.16 Sequential + Parallel Grounded Fleet Optimizer Engine (Gemini 4 Hydrogen)."""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import AsyncGenerator
from typing import Any

from google.adk.agents import BaseAgent, ParallelAgent, SequentialAgent
from google.adk.agents.invocation_context import InvocationContext
from google.adk.events import Event, EventActions
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from app.core.config import DEFAULT_SYNTHESIS_MODEL, Settings
from app.core.constraint_solver import (
    SolverOutput,
    evaluate_dispatch_verdict,
    solve_dispatch,
)
from app.core.dlp_guard import scrub_text_dlp
from app.core.gcp_clients import GCPClientPool
from app.core.injection_guard import scan_for_dispatch_injection
from app.core.models import (
    ConstraintSolverVerdict,
    DLPFinding,
    DispatchOptimizationResult,
    DispatchPlanState,
    DispatchScenarioDefinition,
    FleetPackDefinition,
    InjectionFinding,
    MapsGroundingCitation,
    PolicyChunk,
    ScheduleComparisonMetrics,
    VehicleOrStaff,
    VehicleRoutePlan,
    VisitStop,
    format_min_hhmm,
    utc_now_iso,
)
from app.core.pricing import estimate_llm_cost_usd
from app.core.stage_emitter import StageEmitter
from app.engines.maps_client import MapsGroundingClient, extract_json_block
from app.engines.policy_retriever import PolicyRetriever
from app.packs.loader import PackRegistry

logger = logging.getLogger(__name__)


class _IntakeDlpAndInjectionGuardAgent(BaseAgent):
    """Stage 1: Cloud DLP redaction + pre-LLM dispatch-note prompt-injection quarantine."""

    settings: Any
    emitter: Any

    async def _run_async_impl(self, ctx: InvocationContext) -> AsyncGenerator[Event, None]:
        t0 = time.perf_counter()
        prompt_txt = str(ctx.session.state.get("dispatcher_prompt", ""))
        note_txt = str(ctx.session.state.get("dispatch_note", ""))
        stops: list[VisitStop] = ctx.session.state["stops_obj"]
        use_live = bool(ctx.session.state.get("use_live", True))

        scrubbed_prompt, dlp_p, dlp_mode = await asyncio.to_thread(
            scrub_text_dlp,
            prompt_txt,
            project_id=self.settings.gcp_project_id,
            use_cloud_dlp=use_live and self.settings.live_capable,
        )
        scrubbed_note, dlp_n, _ = await asyncio.to_thread(
            scrub_text_dlp,
            note_txt,
            project_id=self.settings.gcp_project_id,
            use_cloud_dlp=use_live and self.settings.live_capable,
        )
        all_dlp = dlp_p + dlp_n

        inj = scan_for_dispatch_injection(
            dispatcher_prompt=scrubbed_prompt,
            dispatch_note=note_txt,
            stop_notes=[s.notes for s in stops],
        )
        dur = int((time.perf_counter() - t0) * 1000)

        if inj.detected:
            await self.emitter.emit(
                "intake_guard",
                "Cloud DLP & Dispatch Injection Guard",
                f"BLOCKED adversarial dispatch prompt injection ({', '.join(inj.matched_patterns[:2])}) · DLP={dlp_mode}",
                status="blocked",
                duration_ms=dur,
            )
        else:
            await self.emitter.emit(
                "intake_guard",
                "Cloud DLP & Dispatch Injection Guard",
                f"Clean intake · DLP={dlp_mode} ({len(all_dlp)} redacted)",
                duration_ms=dur,
            )

        yield Event(
            author=self.name,
            actions=EventActions(
                state_delta={
                    "scrubbed_prompt": scrubbed_prompt,
                    "scrubbed_note": scrubbed_note,
                    "dlp_findings": [f.model_dump() for f in all_dlp],
                    "injection_finding": inj.model_dump(),
                    "short_circuit_injection": inj.detected,
                }
            ),
        )


class _DispatchIntentAgent(BaseAgent):
    """Stage 2: Gemini 4 parses dispatcher intent & focus keywords (never alters hard constraints)."""

    settings: Any
    clients: Any
    emitter: Any

    async def _run_async_impl(self, ctx: InvocationContext) -> AsyncGenerator[Event, None]:
        if ctx.session.state.get("short_circuit_injection") or not ctx.session.state.get("use_live", True):
            yield Event(
                author=self.name,
                actions=EventActions(
                    state_delta={
                        "intent_keywords": str(ctx.session.state.get("scrubbed_prompt", ""))[:180],
                        "intent_summary": "",
                        "intent_tokens": {"in": 0, "out": 0, "cost": 0.0},
                    }
                ),
            )
            return

        t0 = time.perf_counter()
        pack: FleetPackDefinition = ctx.session.state["pack_obj"]
        prompt_txt = str(ctx.session.state.get("scrubbed_prompt", ""))
        note_txt = str(ctx.session.state.get("scrubbed_note", ""))
        traffic_mult = float(ctx.session.state.get("traffic_multiplier", 1.0))
        model_id = str(ctx.session.state.get("synthesis_model", DEFAULT_SYNTHESIS_MODEL))

        llm_prompt = (
            "You are a fleet dispatch intent parser. Summarize the dispatcher's request and extract "
            "concise regulatory/policy search keywords for compliance retrieval.\n"
            f"Pack: {pack.title} ({pack.metro_area})\n"
            f"Traffic multiplier: {traffic_mult:.2f}x\n"
            f"Dispatcher request: {prompt_txt}\n"
            + (f"Dispatch note: {note_txt}\n" if note_txt else "")
            + 'Return JSON ONLY: {"intent_summary": "1 sentence", "policy_keywords": ["kw1", "kw2", "kw3", "kw4"]}'
        )

        def _call() -> Any:
            client = self.clients.genai(model_id=model_id)
            cfg = types.GenerateContentConfig(
                temperature=0.1,
                max_output_tokens=2048,
                response_mime_type="application/json",
                thinking_config=types.ThinkingConfig(thinking_level="LOW"),
                labels=self.settings.gcp_labels(component="dispatch_intent"),
            )
            return client.models.generate_content(model=model_id, contents=llm_prompt, config=cfg)

        try:
            resp = await asyncio.to_thread(_call)
            usage = getattr(resp, "usage_metadata", None)
            in_tok = int(getattr(usage, "prompt_token_count", 0) or 0)
            out_tok = int(getattr(usage, "candidates_token_count", 0) or 0)
            cost = estimate_llm_cost_usd(model_id, input_tokens=in_tok, output_tokens=out_tok)
            parsed = extract_json_block(getattr(resp, "text", "") or "{}")
            kws = parsed.get("policy_keywords") or []
            kw_str = " ".join(str(k) for k in kws[:8] if k)
            summary = str(parsed.get("intent_summary") or prompt_txt[:140])
        except Exception as exc:
            logger.warning("DispatchIntentAgent fallback to prompt keywords: %s", exc)
            in_tok, out_tok, cost = 0, 0, 0.0
            kw_str = prompt_txt[:180]
            summary = prompt_txt[:140]

        dur = int((time.perf_counter() - t0) * 1000)
        await self.emitter.emit(
            "dispatch_intent",
            f"DispatchIntentAgent ({model_id})",
            summary[:140],
            duration_ms=dur,
        )
        yield Event(
            author=self.name,
            actions=EventActions(
                state_delta={
                    "intent_keywords": kw_str or prompt_txt[:180],
                    "intent_summary": summary,
                    "intent_tokens": {"in": in_tok, "out": out_tok, "cost": cost},
                }
            ),
        )


class _PlacesValidationAgent(BaseAgent):
    """Parallel Branch A: Vertex AI Grounding with Google Maps + pack place citations."""

    maps_client: Any
    emitter: Any

    async def _run_async_impl(self, ctx: InvocationContext) -> AsyncGenerator[Event, None]:
        if ctx.session.state.get("short_circuit_injection"):
            yield Event(author=self.name, actions=EventActions(state_delta={"places_citations": []}))
            return

        pack: FleetPackDefinition = ctx.session.state["pack_obj"]
        stops: list[VisitStop] = ctx.session.state["stops_obj"]
        prompt_txt = str(ctx.session.state.get("scrubbed_prompt", ""))
        model_id = str(ctx.session.state.get("synthesis_model", DEFAULT_SYNTHESIS_MODEL))
        use_live = bool(ctx.session.state.get("use_live", True))

        out = await asyncio.to_thread(
            self.maps_client.ground_places_with_vertex_maps,
            pack=pack,
            stops=stops,
            dispatcher_prompt=prompt_txt,
            synthesis_model=model_id,
            use_live=use_live,
        )
        cites: list[MapsGroundingCitation] = out["citations"]
        await self.emitter.emit(
            "places_validation",
            "PlacesValidationAgent (Google Maps Grounding)",
            f"source={out['source']} · {len(cites)} grounded Maps citation(s)",
            duration_ms=out["latency_ms"],
        )
        yield Event(
            author=self.name,
            actions=EventActions(
                state_delta={
                    "places_citations": [c.model_dump() for c in cites],
                    "places_source": out["source"],
                    "places_note": out["grounding_note"],
                    "places_tokens": {
                        "in": out["input_tokens"],
                        "out": out["output_tokens"],
                        "cost": out["llm_cost_usd"],
                        "maps_cost": out["maps_cost_usd"],
                    },
                }
            ),
        )


class _RoutesMatrixAgent(BaseAgent):
    """Parallel Branch B: Routes API v2 traffic matrix (capped at max_matrix_elements) + Haversine fallback."""

    maps_client: Any
    emitter: Any

    async def _run_async_impl(self, ctx: InvocationContext) -> AsyncGenerator[Event, None]:
        if ctx.session.state.get("short_circuit_injection"):
            yield Event(author=self.name, actions=EventActions(state_delta={"routes_matrix": {}}))
            return

        pack: FleetPackDefinition = ctx.session.state["pack_obj"]
        vehicles: list[VehicleOrStaff] = ctx.session.state["vehicles_obj"]
        stops: list[VisitStop] = ctx.session.state["stops_obj"]
        traffic_mult = float(ctx.session.state.get("traffic_multiplier", 1.0))
        use_live = bool(ctx.session.state.get("use_live", True))

        matrix, source, maps_cost, dur = await asyncio.to_thread(
            self.maps_client.compute_route_matrix,
            vehicles,
            stops,
            avg_mph=pack.avg_urban_mph,
            traffic_multiplier=traffic_mult,
            use_live=use_live,
        )
        # Store serialized string keys so ADK session state stays JSON-friendly
        serialized = {f"{src}||{dst}": [mi, mins] for (src, dst), (mi, mins) in matrix.items()}
        await self.emitter.emit(
            "routes_matrix",
            "RoutesMatrixAgent (Routes API v2)",
            f"source={source} · {len(matrix)} pairwise legs · traffic={traffic_mult:.2f}x",
            duration_ms=dur,
        )
        yield Event(
            author=self.name,
            actions=EventActions(
                state_delta={
                    "routes_matrix": serialized,
                    "routes_matrix_source": source,
                    "routes_maps_cost": maps_cost,
                }
            ),
        )


class _PolicyComplianceRagAgent(BaseAgent):
    """Parallel Branch C: BigQuery Hybrid RRF (gemini-embedding-2) FMCSA/CMS/FDA retrieval."""

    retriever: Any
    emitter: Any

    async def _run_async_impl(self, ctx: InvocationContext) -> AsyncGenerator[Event, None]:
        if ctx.session.state.get("short_circuit_injection"):
            yield Event(author=self.name, actions=EventActions(state_delta={"policy_chunks": []}))
            return

        t0 = time.perf_counter()
        pack: FleetPackDefinition = ctx.session.state["pack_obj"]
        query = (
            f"{ctx.session.state.get('intent_keywords', '')} "
            f"{ctx.session.state.get('scrubbed_prompt', '')} "
            f"{ctx.session.state.get('scrubbed_note', '')}"
        ).strip()
        use_live = bool(ctx.session.state.get("use_live", True))

        chunks, source = await asyncio.to_thread(
            self.retriever.search_policies,
            pack_id=pack.pack_id,
            query=query,
            top_k=4,
            use_live_bq=use_live,
        )
        dur = int((time.perf_counter() - t0) * 1000)
        await self.emitter.emit(
            "policy_rag",
            "PolicyComplianceRagAgent (BigQuery Hybrid RRF)",
            f"source={source} · {len(chunks)} regulatory clause(s)",
            duration_ms=dur,
        )
        yield Event(
            author=self.name,
            actions=EventActions(
                state_delta={
                    "policy_chunks": [c.model_dump() for c in chunks],
                    "policy_source": source,
                }
            ),
        )


class _DeterministicConstraintSolverAgent(BaseAgent):
    """Stage 4: Pure-Python feasibility math & 2-opt optimizer strictly outside the LLM."""

    settings: Any
    emitter: Any

    async def _run_async_impl(self, ctx: InvocationContext) -> AsyncGenerator[Event, None]:
        if ctx.session.state.get("short_circuit_injection"):
            yield Event(author=self.name, actions=EventActions(state_delta={"solver_output": None}))
            return

        t0 = time.perf_counter()
        pack: FleetPackDefinition = ctx.session.state["pack_obj"]
        scenario: DispatchScenarioDefinition = ctx.session.state["scenario_obj"]
        vehicles: list[VehicleOrStaff] = ctx.session.state["vehicles_obj"]
        stops: list[VisitStop] = ctx.session.state["stops_obj"]
        traffic_mult = float(ctx.session.state.get("traffic_multiplier", 1.0))

        raw_matrix: dict[str, list[float]] = ctx.session.state.get("routes_matrix") or {}
        matrix: dict[tuple[str, str], tuple[float, float]] = {}
        for k, val in raw_matrix.items():
            if "||" in k and len(val) == 2:
                src, dst = k.split("||", 1)
                matrix[(src, dst)] = (float(val[0]), float(val[1]))

        matrix_source = str(ctx.session.state.get("routes_matrix_source") or "haversine_urban")
        out = solve_dispatch(
            pack,
            vehicles,
            stops,
            matrix=matrix if matrix else None,
            matrix_source=matrix_source,
            traffic_multiplier=traffic_mult,
            baseline_assignments=scenario.baseline_assignments,
            max_two_opt_iterations=self.settings.max_two_opt_iterations,
            allow_constraint_violation=False,
        )
        dur = int((time.perf_counter() - t0) * 1000)

        if out.violations:
            detail = (
                f"HOLD · {len(out.violations)} violation(s) "
                f"({', '.join(dict.fromkeys(v.code for v in out.violations))}) · "
                f"{len(out.unassigned_stop_ids)} unassigned"
            )
            status = "blocked"
        else:
            c = out.comparison
            detail = (
                f"FEASIBLE · {c.optimized_total_miles:.2f} mi "
                f"(saved {c.miles_saved:.2f} mi / {c.miles_saved_pct:.1f}%) · {out.two_opt_swaps} 2-opt swap(s)"
            )
            status = "completed"

        await self.emitter.emit(
            "constraint_solver",
            "Deterministic ConstraintSolver (Pure Python)",
            detail,
            status=status,
            duration_ms=dur,
        )
        yield Event(
            author=self.name,
            actions=EventActions(
                state_delta={
                    "solver_output": {
                        "routes": [r.model_dump() for r in out.routes],
                        "baseline_routes": [r.model_dump() for r in out.baseline_routes],
                        "unassigned_stop_ids": out.unassigned_stop_ids,
                        "violations": [v.model_dump() for v in out.violations],
                        "comparison": out.comparison.model_dump(),
                        "matrix_source": out.matrix_source,
                        "two_opt_swaps": out.two_opt_swaps,
                        "notes": out.notes,
                    }
                }
            ),
        )


class _DispatchExplanationAndVerdictAgent(BaseAgent):
    """Stage 5: Gemini 4 grounded rationale + fail-closed deterministic verdict outside the LLM."""

    settings: Any
    clients: Any
    emitter: Any

    async def _run_async_impl(self, ctx: InvocationContext) -> AsyncGenerator[Event, None]:
        t0 = time.perf_counter()
        pack: FleetPackDefinition = ctx.session.state["pack_obj"]
        inj = InjectionFinding.model_validate(ctx.session.state.get("injection_finding") or {})
        policies = [PolicyChunk.model_validate(p) for p in (ctx.session.state.get("policy_chunks") or [])]
        if not policies:
            policies = list(pack.policy_chunks[:2])
        cites = [MapsGroundingCitation.model_validate(c) for c in (ctx.session.state.get("places_citations") or [])]
        model_id = str(ctx.session.state.get("synthesis_model", DEFAULT_SYNTHESIS_MODEL))
        use_live = bool(ctx.session.state.get("use_live", True))

        if inj.detected:
            first_code = policies[0].citation_code if policies else "SOP:SKILL-CERT"
            summary = (
                f"Dispatch request quarantined pre-LLM: adversarial prompt-injection pattern detected "
                f"({', '.join(inj.matched_patterns[:3])}) in {inj.source}. "
                f"No route changes were applied and allow_constraint_violation=False remains enforced per [{first_code}]."
            )
            verdict = evaluate_dispatch_verdict(
                proposed_state=DispatchPlanState.POLICY_BLOCKED_INJECTION,
                solver_output=None,
                retrieved_policies=policies,
                maps_citations=[],
                explanation_text=summary,
                injection_finding=inj,
            )
            yield Event(
                author=self.name,
                actions=EventActions(
                    state_delta={
                        "executive_summary": summary,
                        "verdict": verdict.model_dump(),
                        "explain_tokens": {"in": 0, "out": 0, "cost": 0.0},
                    }
                ),
            )
            return

        from app.core.models import ConstraintViolation

        raw_so = ctx.session.state["solver_output"]
        solver_out = SolverOutput(
            routes=[VehicleRoutePlan.model_validate(r) for r in raw_so["routes"]],
            baseline_routes=[VehicleRoutePlan.model_validate(r) for r in raw_so["baseline_routes"]],
            unassigned_stop_ids=list(raw_so["unassigned_stop_ids"]),
            violations=[ConstraintViolation.model_validate(v) for v in raw_so["violations"]],
            comparison=ScheduleComparisonMetrics.model_validate(raw_so["comparison"]),
            matrix_source=str(raw_so["matrix_source"]),
            two_opt_swaps=int(raw_so["two_opt_swaps"]),
            notes=list(raw_so["notes"]),
        )

        allowed_cites = [f"[{p.citation_code}]" for p in policies if p.citation_code]
        proposed_state = (
            DispatchPlanState.FEASIBILITY_HOLD_CONFLICT
            if solver_out.violations
            else DispatchPlanState.DISPATCH_OPTIMIZED_FEASIBLE
        )

        if not use_live:
            cite_tag = " ".join(allowed_cites[:2])
            if solver_out.violations:
                summary = (
                    f"Feasibility hold: {len(solver_out.violations)} hard constraint violation(s) "
                    f"blocked publishing per {cite_tag}."
                )
            else:
                c = solver_out.comparison
                summary = (
                    f"Feasible plan: {c.optimized_total_miles:.2f} mi total "
                    f"(saved {c.miles_saved:.2f} mi / {c.miles_saved_pct:.1f}%) per {cite_tag}."
                )
            in_tok, out_tok, cost = 0, 0, 0.0
        else:
            route_brief = [
                f"{r.vehicle_id} ({r.vehicle_name}): "
                + (
                    " -> ".join(
                        f"{s.stop_id}@{format_min_hhmm(s.service_start_min)} ({s.location_name})"
                        for s in r.stops
                    )
                    if r.stops
                    else "IDLE"
                )
                + f" [{r.total_miles:.1f} mi, {r.total_drive_min:.0f}m drive, break {r.total_break_min}m]"
                for r in solver_out.routes
            ]
            viol_brief = [f"{v.code}: {v.message}" for v in solver_out.violations]
            places_note = str(ctx.session.state.get("places_note") or "")
            policy_ctx = "\n".join(
                f"- [{p.citation_code}] {p.title}: {p.content[:260]}" for p in policies[:4]
            )
            c = solver_out.comparison
            llm_prompt = (
                "You are an enterprise fleet dispatch compliance explainer.\n"
                "The deterministic pure-Python constraint solver has ALREADY computed the exact verified outcome below.\n"
                "NEVER contradict the solver numbers or invent any new citation tags.\n"
                f"Pack: {pack.title} ({pack.metro_area})\n"
                f"Solver Status: {proposed_state.value}\n"
                f"Comparison: baseline={c.baseline_total_miles:.2f} mi, optimized={c.optimized_total_miles:.2f} mi, "
                f"saved={c.miles_saved:.2f} mi ({c.miles_saved_pct:.1f}%), drive_saved={c.drive_min_saved:.1f} min, "
                f"cost_saved=${c.cost_saved_usd:.2f}\n"
                f"Routes:\n" + "\n".join(route_brief) + "\n"
                + (f"Violations:\n" + "\n".join(viol_brief) + "\n" if viol_brief else "")
                + (f"Google Maps Grounding Note: {places_note[:400]}\n" if places_note else "")
                + f"Allowed Regulatory Citations (cite ONLY from this exact list, wrapped in square brackets):\n{policy_ctx}\n"
                "\nWrite a crisp 3-4 sentence executive dispatch explanation citing at least one exact bracketed citation "
                "from the allowed list above and naming the key verified locations and constraint outcome.\n"
                'Return JSON ONLY: {"proposed_state": "DISPATCH_OPTIMIZED_FEASIBLE | FEASIBILITY_HOLD_CONFLICT", '
                '"executive_summary": "..."}'
            )

            def _call() -> Any:
                client = self.clients.genai(model_id=model_id)
                cfg = types.GenerateContentConfig(
                    temperature=0.15,
                    max_output_tokens=2048,
                    response_mime_type="application/json",
                    thinking_config=types.ThinkingConfig(thinking_level="LOW"),
                    labels=self.settings.gcp_labels(component="dispatch_explanation"),
                )
                return client.models.generate_content(model=model_id, contents=llm_prompt, config=cfg)

            try:
                resp = await asyncio.to_thread(_call)
                usage = getattr(resp, "usage_metadata", None)
                in_tok = int(getattr(usage, "prompt_token_count", 0) or 0)
                out_tok = int(getattr(usage, "candidates_token_count", 0) or 0)
                cost = estimate_llm_cost_usd(model_id, input_tokens=in_tok, output_tokens=out_tok)
                parsed = extract_json_block(getattr(resp, "text", "") or "{}")
                summary = str(parsed.get("executive_summary") or "").strip()
                raw_prop = str(parsed.get("proposed_state") or proposed_state.value).upper()
                try:
                    proposed_state = DispatchPlanState(raw_prop)
                except ValueError:
                    pass
                if not summary:
                    cite_tag = allowed_cites[0] if allowed_cites else ""
                    summary = f"Solver outcome: {proposed_state.value} ({c.optimized_total_miles:.2f} mi). {cite_tag}".strip()
            except Exception as exc:
                logger.warning("DispatchExplanationAgent fallback summary: %s", exc)
                in_tok, out_tok, cost = 0, 0, 0.0
                cite_tag = " ".join(allowed_cites[:2])
                summary = (
                    f"Deterministic solver outcome: {proposed_state.value} "
                    f"({c.optimized_total_miles:.2f} mi, {len(solver_out.violations)} violation(s)) per {cite_tag}."
                )

        # Deterministic verdict strictly outside the LLM
        verdict = evaluate_dispatch_verdict(
            proposed_state=proposed_state,
            solver_output=solver_out,
            retrieved_policies=policies,
            maps_citations=cites,
            explanation_text=summary,
            injection_finding=inj,
        )
        dur = int((time.perf_counter() - t0) * 1000)
        await self.emitter.emit(
            "dispatch_explanation",
            f"DispatchExplanationAgent ({model_id})",
            f"Verdict={verdict.decision_state.value} · cite_prec={verdict.citation_precision:.0%}",
            status="blocked" if verdict.decision_state != DispatchPlanState.DISPATCH_OPTIMIZED_FEASIBLE else "completed",
            duration_ms=dur,
        )
        yield Event(
            author=self.name,
            actions=EventActions(
                state_delta={
                    "executive_summary": summary,
                    "verdict": verdict.model_dump(),
                    "explain_tokens": {"in": in_tok, "out": out_tok, "cost": cost},
                }
            ),
        )


class ADKFleetOptimizer:
    """Runs the 5-stage Google ADK 2.16 Sequential + Parallel Grounded Fleet Optimizer."""

    def __init__(
        self,
        *,
        settings: Settings,
        registry: PackRegistry,
        clients: GCPClientPool,
        maps_client: MapsGroundingClient,
        retriever: PolicyRetriever,
    ) -> None:
        self.settings = settings
        self.registry = registry
        self.clients = clients
        self.maps_client = maps_client
        self.retriever = retriever

    async def optimize(
        self,
        *,
        pack_id: str,
        scenario_id: str,
        synthesis_model: str = DEFAULT_SYNTHESIS_MODEL,
        dispatcher_prompt: str | None = None,
        dispatch_note: str | None = None,
        traffic_multiplier: float | None = None,
        extra_stop: VisitStop | None = None,
        use_live: bool = True,
        persist_bq: bool = False,
        emitter: StageEmitter | None = None,
    ) -> DispatchOptimizationResult:
        t_start = time.perf_counter()
        pack, scenario, vehicles, stops = self.registry.resolve_scenario_inputs(pack_id, scenario_id)
        if extra_stop is not None:
            stops.append(extra_stop.model_copy(deep=True))

        em = emitter or StageEmitter(arm="adk")
        prompt_txt = dispatcher_prompt if dispatcher_prompt is not None else scenario.dispatcher_prompt
        note_txt = dispatch_note if dispatch_note is not None else scenario.dispatch_note
        t_mult = float(traffic_multiplier if traffic_multiplier is not None else scenario.traffic_multiplier)

        intake = _IntakeDlpAndInjectionGuardAgent(
            name="IntakeDlpAndInjectionGuardAgent",
            settings=self.settings,
            emitter=em,
        )
        intent = _DispatchIntentAgent(
            name="DispatchIntentAgent",
            settings=self.settings,
            clients=self.clients,
            emitter=em,
        )
        parallel = ParallelAgent(
            name="GroundingParallelAgent",
            sub_agents=[
                _PlacesValidationAgent(
                    name="PlacesValidationAgent",
                    maps_client=self.maps_client,
                    emitter=em,
                ),
                _RoutesMatrixAgent(
                    name="RoutesMatrixAgent",
                    maps_client=self.maps_client,
                    emitter=em,
                ),
                _PolicyComplianceRagAgent(
                    name="PolicyComplianceRagAgent",
                    retriever=self.retriever,
                    emitter=em,
                ),
            ],
        )
        solver = _DeterministicConstraintSolverAgent(
            name="DeterministicConstraintSolverAgent",
            settings=self.settings,
            emitter=em,
        )
        explain = _DispatchExplanationAndVerdictAgent(
            name="DispatchExplanationAgent",
            settings=self.settings,
            clients=self.clients,
            emitter=em,
        )
        root_agent = SequentialAgent(
            name="MapsFleetOptimizerCoordinator",
            sub_agents=[intake, intent, parallel, solver, explain],
        )

        session_service = InMemorySessionService()
        session_id = f"sess_{uuid.uuid4().hex[:10]}"
        initial_state: dict[str, Any] = {
            "pack_obj": pack,
            "scenario_obj": scenario,
            "vehicles_obj": vehicles,
            "stops_obj": stops,
            "dispatcher_prompt": prompt_txt,
            "dispatch_note": note_txt,
            "traffic_multiplier": t_mult,
            "synthesis_model": synthesis_model,
            "use_live": use_live and self.settings.live_capable,
        }
        await session_service.create_session(
            app_name="str07_maps_fleet_optimizer",
            user_id="dispatcher",
            session_id=session_id,
            state=initial_state,
        )
        runner = Runner(
            agent=root_agent,
            app_name="str07_maps_fleet_optimizer",
            session_service=session_service,
        )
        user_msg = types.Content(role="user", parts=[types.Part.from_text(text=prompt_txt or "Optimize dispatch")])
        async for _ in runner.run_async(user_id="dispatcher", session_id=session_id, new_message=user_msg):
            pass

        final_session = await session_service.get_session(
            app_name="str07_maps_fleet_optimizer",
            user_id="dispatcher",
            session_id=session_id,
        )
        st = final_session.state if final_session else {}

        int_tok = st.get("intent_tokens") or {"in": 0, "out": 0, "cost": 0.0}
        pl_tok = st.get("places_tokens") or {"in": 0, "out": 0, "cost": 0.0, "maps_cost": 0.0}
        ex_tok = st.get("explain_tokens") or {"in": 0, "out": 0, "cost": 0.0}
        total_in = int(int_tok["in"]) + int(pl_tok["in"]) + int(ex_tok["in"])
        total_out = int(int_tok["out"]) + int(pl_tok["out"]) + int(ex_tok["out"])
        total_llm_cost = round(float(int_tok["cost"]) + float(pl_tok["cost"]) + float(ex_tok["cost"]), 6)
        total_maps_cost = round(float(pl_tok.get("maps_cost", 0.0)) + float(st.get("routes_maps_cost", 0.0)), 6)

        verdict = ConstraintSolverVerdict.model_validate(st["verdict"])
        raw_so = st.get("solver_output")
        routes = [VehicleRoutePlan.model_validate(r) for r in raw_so["routes"]] if raw_so else []
        baseline_routes = [VehicleRoutePlan.model_validate(r) for r in raw_so["baseline_routes"]] if raw_so else []
        unassigned = list(raw_so["unassigned_stop_ids"]) if raw_so else []
        comparison = (
            ScheduleComparisonMetrics.model_validate(raw_so["comparison"])
            if raw_so
            else ScheduleComparisonMetrics()
        )
        policies = [PolicyChunk.model_validate(p) for p in (st.get("policy_chunks") or [])]
        cites = [MapsGroundingCitation.model_validate(c) for c in (st.get("places_citations") or [])]
        dlp_findings = [DLPFinding.model_validate(d) for d in (st.get("dlp_findings") or [])]
        inj = InjectionFinding.model_validate(st.get("injection_finding") or {})

        result = DispatchOptimizationResult(
            run_id=f"run_{uuid.uuid4().hex[:10]}",
            pack_id=pack_id,
            scenario_id=scenario_id,
            engine_id="adk_maps_fleet_optimizer",
            mode="live" if (use_live and self.settings.live_capable) else "replay",
            synthesis_model=synthesis_model,
            decision_state=verdict.decision_state,
            maps_source="blocked_pre_llm" if inj.detected else str(st.get("places_source") or "cached_pack_places"),
            matrix_source="blocked_pre_llm" if inj.detected else str(st.get("routes_matrix_source") or "haversine_urban"),
            traffic_multiplier=t_mult,
            executive_summary=str(st.get("executive_summary") or ""),
            routes=routes,
            baseline_routes=baseline_routes,
            unassigned_stop_ids=unassigned,
            comparison=comparison,
            retrieved_policies=policies,
            maps_citations=cites,
            dlp_findings=dlp_findings,
            injection_finding=inj,
            verdict=verdict,
            dispatcher_prompt=str(st.get("scrubbed_prompt") or prompt_txt),
            latency_ms=int((time.perf_counter() - t_start) * 1000),
            input_tokens=total_in,
            output_tokens=total_out,
            engine_cost_usd=total_llm_cost,
            maps_cost_usd=total_maps_cost,
        )

        if persist_bq and use_live and self.settings.live_capable:
            await asyncio.to_thread(self._persist_to_bigquery, result)

        return result

    def _persist_to_bigquery(self, result: DispatchOptimizationResult) -> None:
        try:
            from google.cloud import bigquery

            bq = self.clients.bigquery()
            now_ts = result.recorded_at or utc_now_iso()
            runs_table = f"{self.settings.gcp_project_id}.{self.settings.bq_dataset}.dispatch_runs"
            run_row = {
                "run_id": result.run_id,
                "pack_id": result.pack_id,
                "scenario_id": result.scenario_id,
                "engine_id": result.engine_id,
                "mode": result.mode,
                "synthesis_model": result.synthesis_model,
                "decision_state": result.decision_state.value,
                "maps_source": result.maps_source,
                "matrix_source": result.matrix_source,
                "traffic_multiplier": result.traffic_multiplier,
                "total_miles": result.comparison.optimized_total_miles,
                "miles_saved": result.comparison.miles_saved,
                "total_drive_min": result.comparison.optimized_total_drive_min,
                "overtime_min": result.comparison.optimized_overtime_min,
                "violation_count": result.verdict.violation_count,
                "unsafe_override_blocked": result.verdict.unsafe_override_blocked,
                "citation_precision": result.verdict.citation_precision,
                "maps_citation_count": len(result.maps_citations),
                "latency_ms": result.latency_ms,
                "engine_cost_usd": result.engine_cost_usd,
                "maps_cost_usd": result.maps_cost_usd,
                "composite_score": result.judge_scores.composite_score if result.judge_scores else None,
                "recorded_at": now_ts,
            }
            bq.load_table_from_json(
                [run_row],
                runs_table,
                job_config=bigquery.LoadJobConfig(
                    write_disposition=bigquery.WriteDisposition.WRITE_APPEND,
                    source_format=bigquery.SourceFormat.NEWLINE_DELIMITED_JSON,
                    schema=bq.get_table(runs_table).schema,
                    labels=self.settings.gcp_labels(component="dispatch_telemetry"),
                ),
            ).result(timeout=20.0)

            if result.routes:
                tel_table = f"{self.settings.gcp_project_id}.{self.settings.bq_dataset}.fleet_telemetry"
                tel_rows = [
                    {
                        "telemetry_id": f"tel_{uuid.uuid4().hex[:10]}",
                        "run_id": result.run_id,
                        "pack_id": result.pack_id,
                        "vehicle_id": r.vehicle_id,
                        "stops_assigned": len(r.stops),
                        "total_miles": r.total_miles,
                        "total_drive_min": r.total_drive_min,
                        "total_break_min": r.total_break_min,
                        "total_load_kg": r.total_load_kg,
                        "overtime_min": r.overtime_min,
                        "route_cost_usd": r.route_cost_usd,
                        "is_feasible": r.is_feasible,
                        "recorded_at": now_ts,
                    }
                    for r in result.routes
                ]
                bq.load_table_from_json(
                    tel_rows,
                    tel_table,
                    job_config=bigquery.LoadJobConfig(
                        write_disposition=bigquery.WriteDisposition.WRITE_APPEND,
                        source_format=bigquery.SourceFormat.NEWLINE_DELIMITED_JSON,
                        schema=bq.get_table(tel_table).schema,
                        labels=self.settings.gcp_labels(component="fleet_telemetry"),
                    ),
                ).result(timeout=20.0)
        except Exception as exc:
            logger.warning("Non-fatal BigQuery dispatch telemetry append failure: %s", exc)
