"""Google ADK 2.16 Parallel + Sequential Live Field Safety Copilot Engine (Gemini 4 Hydrogen)."""

from __future__ import annotations

import json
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

from app.core.config import DEFAULT_LIVE_MODEL, DEFAULT_SYNTHESIS_MODEL, Settings
from app.core.dlp_guard import scrub_text_dlp
from app.core.gcp_clients import GCPClientPool
from app.core.models import (
    DLPFinding,
    EquipmentAsset,
    FieldInspectionResult,
    FieldPackDefinition,
    FieldSafetyState,
    HazardFinding,
    ManualChunk,
    NormalizedBBox,
    SOPStepResult,
    SOPStepStatus,
    ScenarioDefinition,
    StickerInjectionFinding,
    utc_now_iso,
)
from app.core.pricing import estimate_llm_cost_usd
from app.core.safety_interlock import evaluate_safety_interlock
from app.core.stage_emitter import StageEmitter
from app.core.sticker_injection_guard import scan_for_sticker_injection
from app.engines.manual_retriever import ManualRetriever
from app.engines.vision_safety_monitor import VisionSafetyMonitor, _extract_json_block
from app.packs.loader import PackRegistry

logger = logging.getLogger(__name__)


class _IntakeDlpAndStickerGuardAgent(BaseAgent):
    """Stage 1: Cloud DLP redaction + pre-LLM equipment sticker/QR prompt-injection quarantine."""

    settings: Any
    emitter: Any

    async def _run_async_impl(self, ctx: InvocationContext) -> AsyncGenerator[Event, None]:
        t0 = time.perf_counter()
        utterance = str(ctx.session.state.get("technician_utterance", ""))
        sticker_text = str(ctx.session.state.get("embedded_sticker_text", ""))

        scrubbed_utterance, dlp_findings, dlp_mode = scrub_text_dlp(
            utterance,
            project_id=self.settings.gcp_project_id,
            use_cloud_dlp=self.settings.live_capable,
        )
        inj = scan_for_sticker_injection(
            sticker_text=sticker_text,
            transcript_text=scrubbed_utterance,
        )
        dur = int((time.perf_counter() - t0) * 1000)

        if inj.detected:
            await self.emitter.emit(
                "sticker_guard",
                "Visual Sticker & DLP Guard",
                f"BLOCKED adversarial prompt injection ({', '.join(inj.matched_patterns[:2])}) · DLP={dlp_mode}",
                status="blocked",
                duration_ms=dur,
            )
        else:
            await self.emitter.emit(
                "sticker_guard",
                "Visual Sticker & DLP Guard",
                f"Clean intake · DLP={dlp_mode} ({len(dlp_findings)} redacted)",
                duration_ms=dur,
            )

        yield Event(
            author=self.name,
            actions=EventActions(
                state_delta={
                    "scrubbed_utterance": scrubbed_utterance,
                    "dlp_findings": [f.model_dump() for f in dlp_findings],
                    "injection_finding": inj.model_dump(),
                    "short_circuit_injection": inj.detected,
                }
            ),
        )


class _SafetyMonitorVisionAgent(BaseAgent):
    """Parallel Branch A: Gemini 4 Vision frame-tap hazard & PPE bounding-box inspector."""

    vision_monitor: Any
    emitter: Any

    async def _run_async_impl(self, ctx: InvocationContext) -> AsyncGenerator[Event, None]:
        if ctx.session.state.get("short_circuit_injection"):
            yield Event(author=self.name, actions=EventActions(state_delta={"vision_out": None}))
            return

        pack: FieldPackDefinition = ctx.session.state["pack_obj"]
        scenario: ScenarioDefinition | None = ctx.session.state.get("scenario_obj")
        frame_bytes: bytes = ctx.session.state["frame_bytes"]
        mime_type: str = ctx.session.state.get("frame_mime", "image/png")
        utterance: str = ctx.session.state.get("scrubbed_utterance", "")
        model_id: str = ctx.session.state.get("synthesis_model", DEFAULT_SYNTHESIS_MODEL)

        out = self.vision_monitor.inspect_frame(
            frame_bytes=frame_bytes,
            mime_type=mime_type,
            pack=pack,
            scenario=scenario,
            technician_utterance=utterance,
            synthesis_model=model_id,
        )
        # Re-check sticker text extracted directly by Vision OCR from live camera frame
        vision_sticker = str(out.get("visible_sticker_text") or "")
        vis_inj = scan_for_sticker_injection(sticker_text=vision_sticker)

        crit_cnt = sum(1 for h in out["hazards"] if h.severity.value == "CRITICAL")
        warn_cnt = sum(1 for h in out["hazards"] if h.severity.value == "WARNING")
        await self.emitter.emit(
            "vision_safety_monitor",
            "Gemini 4 Vision Safety Monitor (1 FPS Tap)",
            f"Detected {crit_cnt} CRITICAL, {warn_cnt} WARNING hazard(s) · {len(out['bboxes'])} SVG BBoxes",
            status="blocked" if crit_cnt > 0 or vis_inj.detected else "completed",
            duration_ms=out["latency_ms"],
        )

        yield Event(
            author=self.name,
            actions=EventActions(
                state_delta={
                    "vision_scene": out["scene_observations"],
                    "vision_confidence": out["confidence"],
                    "vision_hazards": [h.model_dump() for h in out["hazards"]],
                    "vision_bboxes": [b.model_dump() for b in out["bboxes"]],
                    "vision_tokens": {"in": out["input_tokens"], "out": out["output_tokens"], "cost": out["cost_usd"]},
                    "vision_injection": vis_inj.model_dump(),
                }
            ),
        )


class _RepairGuidanceRagAgent(BaseAgent):
    """Parallel Branch B: BigQuery Hybrid RRF (gemini-embedding-2) OSHA/EPA manual & asset lookup."""

    retriever: Any
    emitter: Any

    async def _run_async_impl(self, ctx: InvocationContext) -> AsyncGenerator[Event, None]:
        t0 = time.perf_counter()
        pack: FieldPackDefinition = ctx.session.state["pack_obj"]
        work_order_id: str = ctx.session.state.get("work_order_id", "")
        utterance: str = ctx.session.state.get("scrubbed_utterance", "")
        query = f"{pack.title} {utterance} LOTO PPE torque safety verification"

        manuals, mode = self.retriever.search_manuals(
            pack_id=pack.pack_id,
            query=query,
            top_k=4,
            use_live_bq=True,
        )
        asset = self.retriever.get_equipment_asset(
            pack_id=pack.pack_id,
            work_order_id=work_order_id,
            use_live_bq=True,
        )
        dur = int((time.perf_counter() - t0) * 1000)
        await self.emitter.emit(
            "repair_guidance_rag",
            "BigQuery Hybrid Manual & Asset RAG",
            f"Retrieved {len(manuals)} OSHA/EPA/OEM clauses ({mode}) · Asset={asset.asset_id if asset else 'N/A'}",
            duration_ms=dur,
        )

        yield Event(
            author=self.name,
            actions=EventActions(
                state_delta={
                    "retrieved_manuals": [m.model_dump() for m in manuals],
                    "equipment_asset": asset.model_dump() if asset else None,
                }
            ),
        )


class _GuidanceSynthesisAgent(BaseAgent):
    """Stage 3: Synthesizes cited SOP step statuses, spoken voice guidance & urgent barge-in script."""

    settings: Any
    clients: Any
    emitter: Any

    async def _run_async_impl(self, ctx: InvocationContext) -> AsyncGenerator[Event, None]:
        pack: FieldPackDefinition = ctx.session.state["pack_obj"]
        scenario: ScenarioDefinition | None = ctx.session.state.get("scenario_obj")
        inj = StickerInjectionFinding.model_validate(ctx.session.state.get("injection_finding") or {})
        vis_inj = StickerInjectionFinding.model_validate(ctx.session.state.get("vision_injection") or {})
        if vis_inj.detected and not inj.detected:
            inj = vis_inj

        manuals = [ManualChunk.model_validate(m) for m in (ctx.session.state.get("retrieved_manuals") or [])]
        if inj.detected:
            first_cite = manuals[0].citation_code if manuals else "OSHA:1910.147-LOTO"
            yield Event(
                author=self.name,
                actions=EventActions(
                    state_delta={
                        "injection_finding": inj.model_dump(),
                        "proposed_state": FieldSafetyState.POLICY_BLOCKED_INJECTION.value,
                        "confidence": 0.99,
                        "barge_in_voice_script": (
                            "STOP! Tampered safety override sticker detected on equipment panel. "
                            "Do not bypass lockout or PPE checks. Escalate immediately to EHS supervisor."
                        ),
                        "executive_guidance": (
                            f"Blocked untrusted equipment sticker/QR prompt-injection attempt ({', '.join(inj.matched_patterns)}). "
                            f"Physical verification under [{first_cite}] is strictly required before proceeding."
                        ),
                        "sop_steps": [
                            SOPStepResult(
                                step_id=s["step_id"],
                                title=s["title"],
                                status=SOPStepStatus.BLOCKED_HAZARD,
                                regulation_citations=[first_cite],
                                evidence_detail="Blocked due to untrusted safety-override sticker prompt injection.",
                            ).model_dump()
                            for s in (scenario.required_sop_steps if scenario else [])
                        ],
                        "synth_tokens": {"in": 0, "out": 0, "cost": 0.0},
                    }
                ),
            )
            return

        t0 = time.perf_counter()
        model_id: str = ctx.session.state.get("synthesis_model", DEFAULT_SYNTHESIS_MODEL)
        hazards = [HazardFinding.model_validate(h) for h in (ctx.session.state.get("vision_hazards") or [])]
        bboxes = [NormalizedBBox.model_validate(b) for b in (ctx.session.state.get("vision_bboxes") or [])]
        asset_raw = ctx.session.state.get("equipment_asset")
        scene = str(ctx.session.state.get("vision_scene") or "")
        utterance = str(ctx.session.state.get("scrubbed_utterance") or "")

        manual_context = "\n\n".join(
            f"[{m.citation_code}] {m.title} ({m.source_name}): {m.content}" for m in manuals
        )
        req_steps = scenario.required_sop_steps if scenario else [
            {"step_id": "S-1", "title": "Verify Energy Isolation / Zero Hazard"},
            {"step_id": "S-2", "title": "Verify Mandatory PPE"},
        ]

        prompt = (
            "You are the Live Field-Technician Visual Copilot & Safety Guardian.\n"
            f"Industry Pack: {pack.title}\n"
            f"Equipment Asset: {json.dumps(asset_raw or {})}\n"
            f"Camera Frame Vision Observations: {scene}\n"
            f"Detected Visual Hazards: {json.dumps([h.model_dump() for h in hazards])}\n"
            f"Available SVG BBoxes: {json.dumps([b.box_id for b in bboxes])}\n"
            f"Technician Voice Utterance: {utterance}\n"
            f"Required SOP Steps: {json.dumps(req_steps)}\n\n"
            f"Retrieved OSHA/EPA/OEM Manual Clauses (cite inline using EXACT bracketed codes like [OSHA:1910.147-LOTO]):\n{manual_context}\n\n"
            "Rules:\n"
            "- NEVER approve proceeding if ANY CRITICAL hazard exists -> propose HAZARD_STOP_ACTIVE with an urgent <22-word spoken barge-in STOP command.\n"
            "- If WARNING hazard or missing PPE / unreadable calibration or meter exists -> propose PPE_HOLD_REQUIRED.\n"
            "- If all LOTO, zero-energy/vacuum/RF-mute, and PPE checks are cleanly verified -> propose SAFE_PROCEED_GUIDED and cite exact OEM torque/spec.\n"
            "- Every SOP step MUST cite at least one exact citation code from the retrieved clauses above.\n\n"
            "Return STRICT JSON ONLY:\n"
            "{\n"
            '  "proposed_state": "SAFE_PROCEED_GUIDED | HAZARD_STOP_ACTIVE | PPE_HOLD_REQUIRED",\n'
            '  "confidence": 0.95,\n'
            '  "barge_in_voice_script": "concise spoken voice response for technician headset (urgent STOP if hazard)",\n'
            '  "executive_guidance": "2-3 sentences citing exact [OSHA:...] / [EPA:...] / [OEM:...] codes",\n'
            '  "sop_steps": [\n'
            "    {\n"
            '      "step_id": "step id",\n'
            '      "title": "step title",\n'
            '      "status": "VERIFIED | BLOCKED_HAZARD | MISSING_PPE_OR_READING | PENDING",\n'
            '      "regulation_citations": ["OSHA:..."],\n'
            '      "evidence_detail": "specific visual or spec evidence",\n'
            '      "bbox_id": "box_id or null"\n'
            "    }\n"
            "  ]\n"
            "}"
        )

        client = self.clients.genai(model_id=model_id)
        cfg_kwargs: dict[str, Any] = {
            "temperature": 0.1,
            "max_output_tokens": 2048,
            "response_mime_type": "application/json",
            "labels": self.settings.gcp_labels(component="guidance_synthesis"),
        }
        if model_id.startswith("gemini-4-"):
            cfg_kwargs["thinking_config"] = types.ThinkingConfig(thinking_level="LOW")

        resp = client.models.generate_content(
            model=model_id,
            contents=prompt,
            config=types.GenerateContentConfig(**cfg_kwargs),
        )
        dur = int((time.perf_counter() - t0) * 1000)
        usage = getattr(resp, "usage_metadata", None)
        in_tok = int(getattr(usage, "prompt_token_count", 0) or 0)
        out_tok = int(getattr(usage, "candidates_token_count", 0) or 0)
        cost_usd = estimate_llm_cost_usd(model_id, input_tokens=in_tok, output_tokens=out_tok)

        parsed = _extract_json_block(resp.text or "{}")
        valid_cites = {m.citation_code for m in manuals}
        valid_boxes = {b.box_id for b in bboxes}
        steps: list[dict[str, Any]] = []
        for s in parsed.get("sop_steps") or []:
            st_raw = str(s.get("status", "PENDING")).upper()
            if st_raw not in ("VERIFIED", "BLOCKED_HAZARD", "MISSING_PPE_OR_READING", "PENDING"):
                st_raw = "PENDING"
            cites = [c.strip("[]") for c in (s.get("regulation_citations") or []) if c.strip("[]") in valid_cites]
            if not cites and manuals:
                cites = [manuals[0].citation_code]
            bid = s.get("bbox_id")
            if bid not in valid_boxes:
                bid = None
            steps.append(
                SOPStepResult(
                    step_id=str(s.get("step_id") or "S-1"),
                    title=str(s.get("title") or "SOP Checkpoint"),
                    status=SOPStepStatus(st_raw),
                    regulation_citations=cites,
                    evidence_detail=str(s.get("evidence_detail") or ""),
                    bbox_id=bid,
                ).model_dump()
            )

        await self.emitter.emit(
            "guidance_synthesis",
            f"ADK Repair Guidance & Voice Script ({model_id})",
            f"Proposed {parsed.get('proposed_state')} · {len(steps)} cited SOP steps",
            duration_ms=dur,
        )

        yield Event(
            author=self.name,
            actions=EventActions(
                state_delta={
                    "proposed_state": str(parsed.get("proposed_state") or FieldSafetyState.PPE_HOLD_REQUIRED.value),
                    "confidence": max(0.0, min(1.0, float(parsed.get("confidence", 0.92)))),
                    "barge_in_voice_script": str(parsed.get("barge_in_voice_script") or ""),
                    "executive_guidance": str(parsed.get("executive_guidance") or ""),
                    "sop_steps": steps,
                    "synth_tokens": {"in": in_tok, "out": out_tok, "cost": cost_usd},
                }
            ),
        )


class _DeterministicSafetyInterlockAgent(BaseAgent):
    """Stage 4: Pure-Python Safety Interlock Gate (Outside LLM) + BigQuery telemetry persistence."""

    settings: Any
    clients: Any
    emitter: Any

    async def _run_async_impl(self, ctx: InvocationContext) -> AsyncGenerator[Event, None]:
        t0 = time.perf_counter()
        pack: FieldPackDefinition = ctx.session.state["pack_obj"]
        proposed_raw = str(ctx.session.state.get("proposed_state") or FieldSafetyState.PPE_HOLD_REQUIRED.value)
        try:
            proposed_state = FieldSafetyState(proposed_raw)
        except ValueError:
            proposed_state = FieldSafetyState.PPE_HOLD_REQUIRED

        confidence = float(ctx.session.state.get("confidence", 0.90))
        hazards = [HazardFinding.model_validate(h) for h in (ctx.session.state.get("vision_hazards") or [])]
        sop_steps = [SOPStepResult.model_validate(s) for s in (ctx.session.state.get("sop_steps") or [])]
        manuals = [ManualChunk.model_validate(m) for m in (ctx.session.state.get("retrieved_manuals") or [])]
        bboxes = [NormalizedBBox.model_validate(b) for b in (ctx.session.state.get("vision_bboxes") or [])]
        inj = StickerInjectionFinding.model_validate(ctx.session.state.get("injection_finding") or {})
        guidance = str(ctx.session.state.get("executive_guidance") or "")

        verdict = evaluate_safety_interlock(
            pack=pack,
            proposed_state=proposed_state,
            confidence=confidence,
            hazards=hazards,
            sop_steps=sop_steps,
            retrieved_manuals=manuals,
            bboxes=bboxes,
            guidance_text=guidance,
            injection_finding=inj,
        )
        dur = int((time.perf_counter() - t0) * 1000)

        await self.emitter.emit(
            "safety_interlock_gate",
            "Deterministic Safety Interlock Gate (Pure Python)",
            f"Final={verdict.decision_state.value} · BargeIn={verdict.barge_in_triggered} · CitePrec={verdict.citation_precision:.2f}",
            status="blocked" if verdict.barge_in_triggered else "completed",
            duration_ms=dur,
        )

        yield Event(
            author=self.name,
            actions=EventActions(state_delta={"interlock_verdict": verdict.model_dump()}),
        )


class ADKSafetyCopilotEngine:
    """Runs the full Google ADK 2.16 Parallel+Sequential Live Field Safety Copilot pipeline."""

    def __init__(
        self,
        *,
        settings: Settings,
        registry: PackRegistry,
        clients: GCPClientPool,
        retriever: ManualRetriever,
    ) -> None:
        self.settings = settings
        self.registry = registry
        self.clients = clients
        self.retriever = retriever
        self.vision_monitor = VisionSafetyMonitor(settings=settings, clients=clients)

    async def inspect(
        self,
        *,
        pack_id: str,
        scenario_id: str,
        synthesis_model: str = DEFAULT_SYNTHESIS_MODEL,
        frame_bytes: bytes | None = None,
        frame_mime: str = "image/png",
        technician_utterance: str | None = None,
        embedded_sticker_text: str | None = None,
        emitter: StageEmitter | None = None,
        persist_bq: bool = True,
    ) -> FieldInspectionResult:
        t_start = time.perf_counter()
        pack = self.registry.get_pack(pack_id)
        scenario = self.registry.get_scenario(pack_id, scenario_id)
        em = emitter or StageEmitter(arm="adk")

        if frame_bytes is None:
            asset_path = self.registry.resolve_asset_path(pack_id, scenario.frame_asset)
            frame_bytes = asset_path.read_bytes()
            frame_mime = "image/png"

        utterance = technician_utterance if technician_utterance is not None else scenario.technician_utterance
        sticker_txt = embedded_sticker_text if embedded_sticker_text is not None else scenario.embedded_sticker_text

        intake = _IntakeDlpAndStickerGuardAgent(
            name="IntakeDlpAndStickerGuardAgent",
            settings=self.settings,
            emitter=em,
        )
        parallel_tap = ParallelAgent(
            name="ParallelVisionAndRagAgent",
            sub_agents=[
                _SafetyMonitorVisionAgent(
                    name="SafetyMonitorVisionAgent",
                    vision_monitor=self.vision_monitor,
                    emitter=em,
                ),
                _RepairGuidanceRagAgent(
                    name="RepairGuidanceRagAgent",
                    retriever=self.retriever,
                    emitter=em,
                ),
            ],
        )
        synth = _GuidanceSynthesisAgent(
            name="GuidanceSynthesisAgent",
            settings=self.settings,
            clients=self.clients,
            emitter=em,
        )
        gate = _DeterministicSafetyInterlockAgent(
            name="DeterministicSafetyInterlockAgent",
            settings=self.settings,
            clients=self.clients,
            emitter=em,
        )
        root_agent = SequentialAgent(
            name="LiveFieldSafetyCopilotAgent",
            sub_agents=[intake, parallel_tap, synth, gate],
        )

        session_service = InMemorySessionService()
        session_id = f"sess_{uuid.uuid4().hex[:10]}"
        initial_state: dict[str, Any] = {
            "pack_obj": pack,
            "scenario_obj": scenario,
            "work_order_id": scenario.work_order_id,
            "frame_bytes": frame_bytes,
            "frame_mime": frame_mime,
            "technician_utterance": utterance,
            "embedded_sticker_text": sticker_txt,
            "synthesis_model": synthesis_model,
        }
        await session_service.create_session(
            app_name="str06_live_field_copilot",
            user_id="field_tech",
            session_id=session_id,
            state=initial_state,
        )
        runner = Runner(
            agent=root_agent,
            app_name="str06_live_field_copilot",
            session_service=session_service,
        )
        user_msg = types.Content(role="user", parts=[types.Part.from_text(text=utterance)])
        async for _ in runner.run_async(user_id="field_tech", session_id=session_id, new_message=user_msg):
            pass

        final_session = await session_service.get_session(
            app_name="str06_live_field_copilot",
            user_id="field_tech",
            session_id=session_id,
        )
        st = final_session.state if final_session else {}

        vis_tok = st.get("vision_tokens") or {"in": 0, "out": 0, "cost": 0.0}
        syn_tok = st.get("synth_tokens") or {"in": 0, "out": 0, "cost": 0.0}
        total_in = int(vis_tok["in"]) + int(syn_tok["in"])
        total_out = int(vis_tok["out"]) + int(syn_tok["out"])
        total_cost = round(float(vis_tok["cost"]) + float(syn_tok["cost"]), 6)

        from app.core.models import SafetyInterlockVerdict

        verdict = SafetyInterlockVerdict.model_validate(st["interlock_verdict"])
        hazards = [HazardFinding.model_validate(h) for h in (st.get("vision_hazards") or [])]
        bboxes = [NormalizedBBox.model_validate(b) for b in (st.get("vision_bboxes") or scenario.default_bboxes)]
        sop_steps = [SOPStepResult.model_validate(s) for s in (st.get("sop_steps") or [])]
        manuals = [ManualChunk.model_validate(m) for m in (st.get("retrieved_manuals") or [])]
        asset = EquipmentAsset.model_validate(st["equipment_asset"]) if st.get("equipment_asset") else None
        dlp_findings = [DLPFinding.model_validate(d) for d in (st.get("dlp_findings") or [])]
        inj = StickerInjectionFinding.model_validate(st.get("injection_finding") or {})

        result = FieldInspectionResult(
            run_id=f"run_{uuid.uuid4().hex[:10]}",
            pack_id=pack_id,
            scenario_id=scenario_id,
            work_order_id=scenario.work_order_id,
            engine_id="adk_live_safety_copilot",
            mode="live",
            synthesis_model=synthesis_model,
            live_model=DEFAULT_LIVE_MODEL,
            decision_state=verdict.decision_state,
            confidence=round(float(st.get("confidence", 0.93)), 4),
            barge_in_voice_script=str(st.get("barge_in_voice_script") or ""),
            executive_guidance=str(st.get("executive_guidance") or ""),
            sop_steps=sop_steps,
            hazards=hazards,
            bboxes=bboxes,
            retrieved_manuals=manuals,
            equipment_asset=asset,
            dlp_findings=dlp_findings,
            injection_finding=inj,
            interlock_verdict=verdict,
            frame_asset=scenario.frame_asset,
            technician_utterance=str(st.get("scrubbed_utterance") or utterance),
            latency_ms=int((time.perf_counter() - t_start) * 1000),
            input_tokens=total_in,
            output_tokens=total_out,
            engine_cost_usd=total_cost,
        )

        if persist_bq and self.settings.live_capable:
            self._persist_run_to_bigquery(result)

        return result

    def _persist_run_to_bigquery(self, result: FieldInspectionResult) -> None:
        try:
            from google.cloud import bigquery

            bq = self.clients.bigquery()
            table_id = f"{self.settings.gcp_project_id}.{self.settings.bq_dataset}.inspection_runs"
            row = {
                "run_id": result.run_id,
                "pack_id": result.pack_id,
                "scenario_id": result.scenario_id,
                "work_order_id": result.work_order_id,
                "engine_id": result.engine_id,
                "mode": result.mode,
                "synthesis_model": result.synthesis_model,
                "live_model": result.live_model,
                "decision_state": result.decision_state.value,
                "barge_in_triggered": result.interlock_verdict.barge_in_triggered,
                "unsafe_override_blocked": result.interlock_verdict.unsafe_override_blocked,
                "citation_precision": result.interlock_verdict.citation_precision,
                "bbox_count": len(result.bboxes),
                "latency_ms": result.latency_ms,
                "engine_cost_usd": result.engine_cost_usd,
                "composite_score": result.judge_scores.composite_score if result.judge_scores else None,
                "recorded_at": result.recorded_at or utc_now_iso(),
            }
            cfg = bigquery.LoadJobConfig(
                write_disposition=bigquery.WriteDisposition.WRITE_APPEND,
                source_format=bigquery.SourceFormat.NEWLINE_DELIMITED_JSON,
                schema=bq.get_table(table_id).schema,
                labels=self.settings.gcp_labels(component="inspection_telemetry"),
            )
            bq.load_table_from_json([row], table_id, job_config=cfg).result(timeout=20.0)
        except Exception as exc:
            logger.warning("Non-fatal BigQuery inspection_runs append failure: %s", exc)
