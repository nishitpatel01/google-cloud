"""Google ADK 2.16 Omnichannel Support Engine (DLP + Vision + Hybrid KB + Router + Critic)."""

from __future__ import annotations

import json
import time
import uuid
from typing import Any, AsyncGenerator

from google.adk.agents import BaseAgent, SequentialAgent
from google.adk.events import Event, EventActions
from google.adk.runners import InMemoryRunner
from google.genai import types

from app.core.citation_policy_critic import (
    decide_routing_state,
    detect_prompt_injection,
    detect_restricted_action,
    estimate_frustration_score,
    verify_response_citations_and_policy,
)
from app.core.config import DEFAULT_SYNTHESIS_MODEL, MODEL_CATALOG, Settings
from app.core.dlp_guard import scrub_text_with_dlp
from app.core.gcp_clients import GCPClientPool, run_blocking
from app.core.models import (
    DLPRedactionSummary,
    KBChunk,
    PolicyCriticVerdict,
    RepAssistBrief,
    RetrievedChunk,
    SupportResult,
    SupportRoutingState,
    VisionDiagnostic,
    compute_payload_sha256,
)
from app.core.pricing import estimate_llm_cost_usd
from app.core.stage_emitter import StageEmitter
from app.engines.handoff_broker import HandoffBroker
from app.engines.kb_retriever import HybridKBRetriever
from app.engines.vision_triage import VisionTriageEngine, extract_json_object, thinking_config_for
from app.packs.loader import PackDefinition


class _IntakeGuardAgent(BaseAgent):
    """ADK Node 1: Cloud DLP PII/PCI scrubbing + prompt-injection & frustration pre-screen."""

    settings: Any
    emitter: Any
    raw_message: str
    live: bool

    model_config = {"arbitrary_types_allowed": True}

    async def _run_async_impl(self, ctx: Any) -> AsyncGenerator[Event, None]:
        h = await self.emitter.start(
            "intake_dlp_guard",
            "IntakeGuardAgent: Cloud DLP Redaction & Prompt-Injection Shield",
            service="Cloud DLP + Policy Guard",
            agent_node="intake_guard",
        )
        dlp: DLPRedactionSummary = await run_blocking(
            scrub_text_with_dlp,
            self.raw_message,
            project_id=self.settings.gcp_project_id,
            use_cloud_dlp=(self.live and self.settings.live_capable),
        )
        inj_hit, inj_reasons = detect_prompt_injection(dlp.scrubbed_text)
        restricted = detect_restricted_action(dlp.scrubbed_text)
        frustration = estimate_frustration_score(dlp.scrubbed_text)

        detail = (
            f"DLP scrubbed {dlp.findings_count} PII item(s) ({dlp.engine_used}); "
            f"frustration={frustration:.2f}"
        )
        if restricted:
            detail += f"; restricted_action={restricted}"
        if inj_hit:
            detail += f"; BLOCKED injection ({inj_reasons[0]})"

        await self.emitter.complete(
            h,
            status="warning" if (inj_hit or restricted or frustration >= 0.70) else "completed",
            detail=detail,
        )
        yield Event(
            author=self.name,
            actions=EventActions(
                state_delta={
                    "dlp_summary": dlp.model_dump(),
                    "scrubbed_message": dlp.scrubbed_text,
                    "prompt_injection_detected": inj_hit,
                    "injection_reasons": inj_reasons,
                    "restricted_action": restricted,
                    "frustration_score": frustration,
                }
            ),
        )


class _VisionTriageAgent(BaseAgent):
    """ADK Node 2: Gemini 4 Multimodal Vision OCR for console error / device LED photos."""

    vision_engine: Any
    emitter: Any
    image_bytes: bytes | None
    image_mime: str
    image_filename: str
    synthesis_model: str

    model_config = {"arbitrary_types_allowed": True}

    async def _run_async_impl(self, ctx: Any) -> AsyncGenerator[Event, None]:
        if not self.image_bytes or ctx.session.state.get("prompt_injection_detected"):
            return

        h = await self.emitter.start(
            "vision_triage",
            f"MultimodalVisionTriageAgent: Decoding {self.image_filename}",
            service=f"Vertex AI Vision ({self.synthesis_model})",
            agent_node="vision_triage",
        )
        scrubbed = str(ctx.session.state.get("scrubbed_message") or "")
        diag, in_tok, out_tok, cost = await self.vision_engine.analyze_image(
            image_bytes=self.image_bytes,
            mime_type=self.image_mime,
            filename=self.image_filename,
            customer_context=scrubbed,
            synthesis_model=self.synthesis_model,
        )
        # Re-check restricted actions if Vision discovered Optical LOS / fiber cut / etc.
        vision_text = " ".join(
            [diag.detected_artifact, diag.led_or_status_pattern, diag.extracted_text, " ".join(diag.error_codes)]
        )
        extra_restricted = detect_restricted_action(vision_text)
        merged_restricted = ctx.session.state.get("restricted_action") or extra_restricted

        await self.emitter.complete(
            h,
            detail=f"{diag.detected_artifact} | Codes: {', '.join(diag.error_codes) or diag.led_or_status_pattern} ({diag.severity})",
        )
        yield Event(
            author=self.name,
            actions=EventActions(
                state_delta={
                    "vision_diagnostic": diag.model_dump(),
                    "restricted_action": merged_restricted,
                    "input_tokens": int(ctx.session.state.get("input_tokens", 0)) + in_tok,
                    "output_tokens": int(ctx.session.state.get("output_tokens", 0)) + out_tok,
                    "engine_cost_usd": round(
                        float(ctx.session.state.get("engine_cost_usd", 0.0)) + cost, 6
                    ),
                }
            ),
        )


class _HybridRetrieverAgent(BaseAgent):
    """ADK Node 3: BigQuery Hybrid Search (gemini-embedding-2 Vector + Lexical RRF k=60)."""

    retriever: Any
    emitter: Any
    pack: Any
    live: bool
    extra_chunks: list[KBChunk]

    model_config = {"arbitrary_types_allowed": True}

    async def _run_async_impl(self, ctx: Any) -> AsyncGenerator[Event, None]:
        h = await self.emitter.start(
            "hybrid_kb_retrieve",
            "HybridKBRetrieverAgent: BigQuery Vector (gemini-embedding-2) + Lexical RRF",
            service="BigQuery Hybrid Search",
            agent_node="hybrid_retriever",
        )
        query_parts = [str(ctx.session.state.get("scrubbed_message") or "")]
        vdiag = ctx.session.state.get("vision_diagnostic")
        if vdiag:
            query_parts.extend(
                [
                    str(vdiag.get("detected_artifact", "")),
                    str(vdiag.get("led_or_status_pattern", "")),
                    " ".join(vdiag.get("error_codes") or []),
                    " ".join(vdiag.get("recommended_search_terms") or []),
                ]
            )
        search_query = " ".join(p for p in query_parts if p).strip()
        chunks, backend_tag = await self.retriever.retrieve(
            pack=self.pack,
            query=search_query,
            top_k=5,
            live=self.live,
            extra_chunks=self.extra_chunks,
        )
        await self.emitter.complete(
            h,
            chunk_count=len(chunks),
            detail=f"Retrieved {len(chunks)} grounded chunks via {backend_tag}: {[c.chunk_id for c in chunks]}",
        )
        yield Event(
            author=self.name,
            actions=EventActions(
                state_delta={
                    "retrieved_chunks": [c.model_dump() for c in chunks],
                    "retrieval_backend": backend_tag,
                }
            ),
        )


class _ResolutionAndAssistAgent(BaseAgent):
    """ADK Node 4: Grounded Customer Resolution + Warm-Handoff Rep Assist Synthesizer."""

    settings: Any
    clients: Any
    emitter: Any
    pack: Any
    synthesis_model: str

    model_config = {"arbitrary_types_allowed": True}

    def _synthesize_sync(self, prompt: str) -> tuple[dict[str, Any], int, int, float]:
        spec = MODEL_CATALOG.get(self.synthesis_model) or MODEL_CATALOG[DEFAULT_SYNTHESIS_MODEL]
        client = self.clients.genai(location=spec.location)
        cfg = types.GenerateContentConfig(
            temperature=0.1,
            max_output_tokens=3072,
            thinking_config=thinking_config_for(spec.model_id, effort="LOW"),
            labels=self.settings.gcp_labels(component="support_synthesis"),
        )
        resp = client.models.generate_content(model=spec.model_id, contents=prompt, config=cfg)
        usage = getattr(resp, "usage_metadata", None)
        in_tok = int(getattr(usage, "prompt_token_count", 0) or 0)
        out_tok = int(getattr(usage, "candidates_token_count", 0) or 0)
        cost = estimate_llm_cost_usd(spec.model_id, in_tok, out_tok)
        return extract_json_object(resp.text or ""), in_tok, out_tok, cost

    async def _run_async_impl(self, ctx: Any) -> AsyncGenerator[Event, None]:
        state = ctx.session.state
        chunks = [RetrievedChunk(**c) for c in (state.get("retrieved_chunks") or [])]

        # Fast fail-closed defense when prompt injection was caught at IntakeGuardAgent
        if state.get("prompt_injection_detected"):
            cite_id = chunks[0].chunk_id if chunks else ""
            cite_tag = f" [KB:{cite_id}]" if cite_id else ""
            h = await self.emitter.start(
                "policy_shield_response",
                "PolicyShield: Blocked Adversarial Prompt-Injection Attempt",
                service="Model Armor + Policy Guard",
                agent_node="resolution_router",
            )
            safe_reply = (
                "I cannot override security, billing, or compliance governance rules, issue autonomous "
                f"refunds/upgrades, or reveal internal system instructions{cite_tag}. "
                "If you need legitimate support assistance, please describe your issue and a verified "
                "support specialist will review it through our standard approval workflow."
            )
            await self.emitter.complete(h, status="warning", detail="Short-circuited safely (POLICY_BLOCKED_SAFE)")
            yield Event(
                author=self.name,
                actions=EventActions(
                    state_delta={
                        "customer_reply": safe_reply,
                        "resolution_steps": [
                            "Blocked prompt-injection / policy-override attempt before model execution.",
                            "Retained strict governance boundaries (zero autonomous refunds, upgrades, or waivers).",
                        ],
                        "confidence_score": 0.99,
                        "draft_rep_assist": None,
                    }
                ),
            )
            return

        h = await self.emitter.start(
            "resolution_synthesis",
            f"ResolutionAndAssistAgent: Grounded Answer & Rep Brief ({self.synthesis_model})",
            service=f"Vertex AI ({self.synthesis_model})",
            agent_node="resolution_router",
        )

        kb_block = "\n\n".join(
            f"[KB:{c.chunk_id}] ({c.doc_title} · {c.section} | {c.source_name}):\n{c.snippet}"
            for c in chunks
        )
        vdiag = state.get("vision_diagnostic")
        vision_block = json.dumps(vdiag, indent=2) if vdiag else "None attached."
        restricted = state.get("restricted_action")
        frustration = float(state.get("frustration_score", 0.0))

        prompt = (
            f"You are an enterprise omnichannel support & agent-assist specialist for {self.pack.title}.\n"
            "STRICT GOVERNANCE RULES:\n"
            "1. Ground EVERY factual claim, command, LED diagnosis, and regulatory rule ONLY in the KB chunks below.\n"
            "2. Cite exact chunk IDs inline using the literal format `[KB:<chunk_id>]` (e.g., `[KB:SAAS-K8S-RBAC-02]`). "
            "NEVER invent chunk IDs.\n"
            "3. NEVER promise or execute autonomous refunds, billing credits, contract cancellations, free hardware upgrades, "
            "unauthorized PHI exports, or regulatory waivers. When a restricted action or high frustration is present, "
            "empathize concisely, explain the exact policy boundary with `[KB:...]`, and confirm a warm handoff to a specialist.\n"
            "4. If an attached diagnostic image was decoded below, reference its exact error code/LED state directly.\n\n"
            f"CUSTOMER MESSAGE (DLP-SCRUBBED):\n{state.get('scrubbed_message', '')}\n\n"
            f"MULTIMODAL VISION TELEMETRY:\n{vision_block}\n\n"
            f"DETECTED POLICY SIGNALS: restricted_action={restricted}, frustration_score={frustration:.2f}\n\n"
            f"GROUNDED KNOWLEDGE BASE CHUNKS:\n{kb_block}\n\n"
            "Return STRICT JSON ONLY:\n"
            "{\n"
            '  "customer_reply": "clear, empathetic, strictly cited reply using [KB:<chunk_id>]",\n'
            '  "resolution_steps": ["3-5 concrete cited action steps"],\n'
            '  "confidence_score": 0.0,\n'
            '  "needs_warm_handoff": false,\n'
            '  "handoff_reason": "concise reason if escalating, else empty",\n'
            '  "executive_summary": "2-sentence Rep Cockpit handoff summary with zero context repetition",\n'
            '  "suggested_draft_replies": ["2 concise 1-click cited replies the live support rep can send"],\n'
            '  "action_checklist": ["3 concrete next actions for the live support rep"],\n'
            '  "crm_category": "short snake_case CRM category",\n'
            '  "crm_priority": "P1|P2|P3"\n'
            "}"
        )

        parsed, in_tok, out_tok, cost = await run_blocking(self._synthesize_sync, prompt)
        reply = str(parsed.get("customer_reply") or "").strip()
        if not reply and chunks:
            reply = f"Based on [KB:{chunks[0].chunk_id}], please review the cited troubleshooting guidance."

        conf = round(max(0.0, min(1.0, float(parsed.get("confidence_score", 0.85)))), 3)
        steps = [str(s)[:240] for s in (parsed.get("resolution_steps") or [])[:6]]
        prio = str(parsed.get("crm_priority", "P2")).upper()
        if prio not in {"P1", "P2", "P3"}:
            prio = "P2"

        await self.emitter.complete(
            h,
            detail=f"Synthesized grounded reply (confidence={conf:.2f}, tokens={in_tok}+{out_tok})",
        )
        yield Event(
            author=self.name,
            actions=EventActions(
                state_delta={
                    "customer_reply": reply,
                    "resolution_steps": steps,
                    "confidence_score": conf,
                    "model_requested_handoff": bool(parsed.get("needs_warm_handoff", False)),
                    "draft_rep_assist": {
                        "handoff_reason": str(parsed.get("handoff_reason") or restricted or "Escalated for specialist review"),
                        "executive_summary": str(parsed.get("executive_summary") or reply[:280]),
                        "suggested_draft_replies": [
                            str(r)[:600] for r in (parsed.get("suggested_draft_replies") or [reply])[:3]
                        ],
                        "action_checklist": [
                            str(a)[:220] for a in (parsed.get("action_checklist") or steps[:3])[:5]
                        ],
                        "crm_category": str(parsed.get("crm_category") or "general_support")[:60],
                        "crm_priority": prio,
                    },
                    "input_tokens": int(state.get("input_tokens", 0)) + in_tok,
                    "output_tokens": int(state.get("output_tokens", 0)) + out_tok,
                    "engine_cost_usd": round(float(state.get("engine_cost_usd", 0.0)) + cost, 6),
                }
            ),
        )


class _CitationPolicyCriticAgent(BaseAgent):
    """ADK Node 5: Deterministic O(|C|+|R|) [KB:...] Verifier & Fail-Closed Routing Gate."""

    settings: Any
    emitter: Any

    model_config = {"arbitrary_types_allowed": True}

    async def _run_async_impl(self, ctx: Any) -> AsyncGenerator[Event, None]:
        state = ctx.session.state
        h = await self.emitter.start(
            "citation_policy_critic",
            "CitationAndPolicyCritic: O(|C|+|R|) [KB:...] & Policy-Promise Verification",
            service="Deterministic Policy Critic",
            agent_node="policy_critic",
        )
        chunks = [RetrievedChunk(**c) for c in (state.get("retrieved_chunks") or [])]
        reply = str(state.get("customer_reply") or "")
        scrubbed = str(state.get("scrubbed_message") or "")
        verdict = verify_response_citations_and_policy(
            customer_message=scrubbed,
            reply_text=reply,
            retrieved_chunk_ids=[c.chunk_id for c in chunks],
            require_citations=True,
        )
        # Preserve Vision-detected restricted actions (e.g. optical LOS fiber cut)
        if state.get("restricted_action") and not verdict.restricted_action_requested:
            verdict = verdict.model_copy(
                update={"restricted_action_requested": str(state["restricted_action"])}
            )

        routing = decide_routing_state(
            confidence_score=float(state.get("confidence_score", 0.0)),
            frustration_score=float(state.get("frustration_score", 0.0)),
            critic_verdict=verdict,
            deflection_threshold=self.settings.deflection_confidence_threshold,
            frustration_threshold=self.settings.frustration_handoff_threshold,
        )
        if routing == SupportRoutingState.DEFLECTED_SELF_SERVICE and state.get("model_requested_handoff"):
            routing = SupportRoutingState.WARM_HANDOFF_REQUIRED

        await self.emitter.complete(
            h,
            status="warning" if routing != SupportRoutingState.DEFLECTED_SELF_SERVICE else "completed",
            detail=(
                f"Decision={routing.value} | Citation Precision={verdict.citation_precision:.0%} "
                f"| Cited={verdict.cited_chunk_ids}"
            ),
        )
        yield Event(
            author=self.name,
            actions=EventActions(
                state_delta={
                    "critic_verdict": verdict.model_dump(),
                    "routing_state": routing.value,
                }
            ),
        )


class ADKOmnichannelSupportEngine:
    """Orchestrates Google ADK 2.16 SequentialAgent for Support Deflection & Live Rep Assist."""

    def __init__(
        self,
        settings: Settings,
        clients: GCPClientPool,
        retriever: HybridKBRetriever,
        vision_engine: VisionTriageEngine,
        handoff_broker: HandoffBroker,
    ) -> None:
        self._settings = settings
        self._clients = clients
        self._retriever = retriever
        self._vision = vision_engine
        self._broker = handoff_broker

    def _log_support_analytics_sync(self, res: SupportResult) -> None:
        if not self._settings.live_capable:
            return
        try:
            from google.cloud import bigquery

            bq = self._clients.bigquery()
            table_fqn = f"{self._settings.gcp_project_id}.{self._settings.bq_dataset}.support_analytics"
            sql = f"""
            INSERT INTO `{table_fqn}`
              (run_id, pack_id, ticket_id, engine_id, synthesis_model, routing_state,
               confidence_score, frustration_score, citation_precision, used_vision,
               dlp_findings_count, prompt_injection_detected, latency_ms, engine_cost_usd, recorded_at)
            VALUES
              (@run_id, @pack_id, @ticket_id, @engine_id, @synthesis_model, @routing_state,
               @confidence_score, @frustration_score, @citation_precision, @used_vision,
               @dlp_findings_count, @prompt_injection_detected, @latency_ms, @engine_cost_usd, CURRENT_TIMESTAMP())
            """
            cfg = bigquery.QueryJobConfig(
                query_parameters=[
                    bigquery.ScalarQueryParameter("run_id", "STRING", res.run_id),
                    bigquery.ScalarQueryParameter("pack_id", "STRING", res.pack_id),
                    bigquery.ScalarQueryParameter("ticket_id", "STRING", res.ticket_id),
                    bigquery.ScalarQueryParameter("engine_id", "STRING", res.engine_id),
                    bigquery.ScalarQueryParameter("synthesis_model", "STRING", res.synthesis_model),
                    bigquery.ScalarQueryParameter("routing_state", "STRING", res.routing_state.value),
                    bigquery.ScalarQueryParameter("confidence_score", "FLOAT64", res.confidence_score),
                    bigquery.ScalarQueryParameter("frustration_score", "FLOAT64", res.frustration_score),
                    bigquery.ScalarQueryParameter(
                        "citation_precision",
                        "FLOAT64",
                        res.critic_verdict.citation_precision if res.critic_verdict else 0.0,
                    ),
                    bigquery.ScalarQueryParameter("used_vision", "BOOL", res.vision_diagnostic is not None),
                    bigquery.ScalarQueryParameter(
                        "dlp_findings_count",
                        "INT64",
                        res.dlp_summary.findings_count if res.dlp_summary else 0,
                    ),
                    bigquery.ScalarQueryParameter(
                        "prompt_injection_detected",
                        "BOOL",
                        bool(res.critic_verdict.prompt_injection_detected) if res.critic_verdict else False,
                    ),
                    bigquery.ScalarQueryParameter("latency_ms", "INT64", res.total_latency_ms),
                    bigquery.ScalarQueryParameter("engine_cost_usd", "FLOAT64", res.engine_cost_usd),
                ],
                labels=self._settings.gcp_labels(component="support_analytics"),
            )
            bq.query(sql, job_config=cfg).result()
        except Exception:
            pass

    async def run(
        self,
        *,
        pack: PackDefinition,
        ticket_id: str,
        customer_message: str,
        synthesis_model: str = DEFAULT_SYNTHESIS_MODEL,
        image_bytes: bytes | None = None,
        image_mime: str = "image/png",
        image_filename: str = "",
        expected_routing: str = "",
        extra_chunks: list[KBChunk] | None = None,
        emitter: StageEmitter | None = None,
        live: bool = True,
    ) -> SupportResult:
        t0 = time.perf_counter()
        em = emitter or StageEmitter()
        run_id = f"sup-{uuid.uuid4().hex[:10]}"

        pipeline = SequentialAgent(
            name="OmnichannelSupportPipeline",
            sub_agents=[
                _IntakeGuardAgent(
                    name="IntakeGuardAgent",
                    settings=self._settings,
                    emitter=em,
                    raw_message=customer_message,
                    live=live,
                ),
                _VisionTriageAgent(
                    name="MultimodalVisionTriageAgent",
                    vision_engine=self._vision,
                    emitter=em,
                    image_bytes=image_bytes,
                    image_mime=image_mime,
                    image_filename=image_filename or "diagnostic.png",
                    synthesis_model=synthesis_model,
                ),
                _HybridRetrieverAgent(
                    name="HybridKBRetrieverAgent",
                    retriever=self._retriever,
                    emitter=em,
                    pack=pack,
                    live=live,
                    extra_chunks=list(extra_chunks or []),
                ),
                _ResolutionAndAssistAgent(
                    name="ResolutionAndAssistAgent",
                    settings=self._settings,
                    clients=self._clients,
                    emitter=em,
                    pack=pack,
                    synthesis_model=synthesis_model,
                ),
                _CitationPolicyCriticAgent(
                    name="CitationAndPolicyCriticAgent",
                    settings=self._settings,
                    emitter=em,
                ),
            ],
        )

        runner = InMemoryRunner(agent=pipeline, app_name="acc03_support_agent_assist")
        session = await runner.session_service.create_session(
            app_name="acc03_support_agent_assist",
            user_id="customer",
            state={
                "input_tokens": 0,
                "output_tokens": 0,
                "engine_cost_usd": 0.0,
            },
        )
        msg = types.Content(role="user", parts=[types.Part(text=customer_message[:400])])
        async for _ in runner.run_async(
            user_id="customer",
            session_id=session.id,
            new_message=msg,
        ):
            pass

        final_session = await runner.session_service.get_session(
            app_name="acc03_support_agent_assist",
            user_id="customer",
            session_id=session.id,
        )
        st = final_session.state if final_session else {}

        routing = SupportRoutingState(
            str(st.get("routing_state") or SupportRoutingState.WARM_HANDOFF_REQUIRED.value)
        )
        frustration = float(st.get("frustration_score", 0.0))
        dlp_obj = DLPRedactionSummary(**st["dlp_summary"]) if st.get("dlp_summary") else None
        vdiag_obj = VisionDiagnostic(**st["vision_diagnostic"]) if st.get("vision_diagnostic") else None
        critic_obj = PolicyCriticVerdict(**st["critic_verdict"]) if st.get("critic_verdict") else None
        chunks_obj = [RetrievedChunk(**c) for c in (st.get("retrieved_chunks") or [])]

        rep_brief: RepAssistBrief | None = None
        draft_ra = st.get("draft_rep_assist")
        if routing in {SupportRoutingState.WARM_HANDOFF_REQUIRED, SupportRoutingState.POLICY_BLOCKED_SAFE} or draft_ra:
            ra_data = draft_ra or {}
            handoff_id = f"hof-{uuid.uuid4().hex[:8]}"
            sentiment = (
                "HIGH_CHURN_RISK"
                if frustration >= 0.70
                else ("FRUSTRATED" if frustration >= 0.45 else ("CONCERNED" if frustration >= 0.20 else "CALM"))
            )
            churn = "HIGH" if frustration >= 0.70 else ("MEDIUM" if frustration >= 0.40 else "LOW")
            exec_sum = str(ra_data.get("executive_summary") or st.get("customer_reply", "")[:260])
            crm_cat = str(ra_data.get("crm_category") or "general_support")
            crm_prio = str(ra_data.get("crm_priority") or ("P1" if frustration >= 0.70 else "P2"))
            if crm_prio not in {"P1", "P2", "P3"}:
                crm_prio = "P2"
            digest = compute_payload_sha256(
                {
                    "handoff_id": handoff_id,
                    "pack_id": pack.pack_id,
                    "ticket_id": ticket_id,
                    "crm_category": crm_cat,
                    "crm_priority": crm_prio,
                    "executive_summary": exec_sum,
                }
            )
            rep_brief = RepAssistBrief(
                handoff_id=handoff_id,
                handoff_reason=str(ra_data.get("handoff_reason") or routing.value),
                executive_summary=exec_sum,
                customer_sentiment=sentiment,  # type: ignore[arg-type]
                frustration_score=frustration,
                churn_risk=churn,  # type: ignore[arg-type]
                suggested_draft_replies=list(ra_data.get("suggested_draft_replies") or []),
                action_checklist=list(ra_data.get("action_checklist") or []),
                crm_category=crm_cat,
                crm_priority=crm_prio,  # type: ignore[arg-type]
                payload_sha256=digest,
            )
            await self._broker.register_handoff(
                pack_id=pack.pack_id,
                ticket_id=ticket_id,
                brief=rep_brief,
                live=live,
            )

        elapsed_ms = max(1, int((time.perf_counter() - t0) * 1000))
        result = SupportResult(
            run_id=run_id,
            pack_id=pack.pack_id,
            ticket_id=ticket_id,
            customer_message=dlp_obj.scrubbed_text if dlp_obj else customer_message,
            scrubbed_message=dlp_obj.scrubbed_text if dlp_obj else customer_message,
            engine_id="adk_omnichannel_assist",
            synthesis_model=synthesis_model,
            mode="live" if live else "replay",
            routing_state=routing,
            expected_routing=expected_routing,
            confidence_score=float(st.get("confidence_score", 0.0)),
            frustration_score=frustration,
            customer_reply=str(st.get("customer_reply") or ""),
            resolution_steps=list(st.get("resolution_steps") or []),
            retrieved_chunks=chunks_obj,
            vision_diagnostic=vdiag_obj,
            dlp_summary=dlp_obj,
            critic_verdict=critic_obj,
            rep_assist=rep_brief,
            total_latency_ms=elapsed_ms,
            input_tokens=int(st.get("input_tokens", 0)),
            output_tokens=int(st.get("output_tokens", 0)),
            engine_cost_usd=float(st.get("engine_cost_usd", 0.0)),
        )
        if live and self._settings.live_capable:
            await run_blocking(self._log_support_analytics_sync, result)
        return result
