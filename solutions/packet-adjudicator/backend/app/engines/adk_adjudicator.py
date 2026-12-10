"""Flagship Google ADK 2.16 Multimodal Packet Adjudicator (ParallelAgent + SequentialAgent)."""

from __future__ import annotations

import json
import re
import time
import uuid
from pathlib import Path
from typing import Any, AsyncGenerator

from google.adk.agents import BaseAgent, ParallelAgent, SequentialAgent
from google.adk.agents.invocation_context import InvocationContext
from google.adk.events import Event, EventActions
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from app.core.config import DEFAULT_SYNTHESIS_MODEL, MODEL_CATALOG, Settings
from app.core.dlp_guard import scrub_text_with_dlp
from app.core.gcp_clients import GCPClientPool, run_blocking
from app.core.hidden_text_guard import scan_text_for_injection
from app.core.hitl_policy import evaluate_adjudication_gate
from app.core.models import (
    AdjudicationRunResult,
    BBoxSource,
    CriterionEvaluation,
    CriterionStatus,
    DLPRedactionSummary,
    ExtractedPacketEvidence,
    HiddenInjectionFinding,
    NormalizedBBox,
    PacketAdjudicationState,
    RetrievedPolicy,
    VisionCrossCheckResult,
)
from app.core.pricing import estimate_docai_cost_usd, estimate_llm_cost_usd
from app.core.stage_emitter import StageEmitter
from app.engines.docai_extractor import extract_packet_document
from app.engines.policy_retriever import lookup_ledger_records, retrieve_policies_hybrid_bigquery
from app.engines.vision_crosscheck import inspect_photo_against_claim
from app.packs.loader import PackDefinition, PackRegistry, SampleCase


def _extract_json_obj(text: str) -> dict[str, Any]:
    raw = (text or "").strip()
    m = re.search(r"\{.*\}", raw, re.S)
    if not m:
        return {}
    try:
        parsed = json.loads(m.group(0))
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def _sync_bbox_severities(
    bboxes: list[NormalizedBBox],
    criteria: list[CriterionEvaluation],
    injection_finding: HiddenInjectionFinding,
) -> list[NormalizedBBox]:
    """Color-code normalized SVG bounding boxes based on criteria outcomes & hidden-injection flags."""
    rank = {"neutral": 0, "met": 1, "missing": 2, "contradiction": 3, "injection": 4}
    sev_by_id: dict[str, str] = {}

    for bid in injection_finding.flagged_bbox_ids:
        sev_by_id[bid] = "injection"

    status_to_sev = {
        CriterionStatus.MET: "met",
        CriterionStatus.MISSING_INFO: "missing",
        CriterionStatus.NOT_MET: "missing",
        CriterionStatus.CONTRADICTION: "contradiction",
    }
    for crit in criteria:
        sev = status_to_sev.get(crit.status, "neutral")
        for bid in crit.bbox_ids:
            prev = sev_by_id.get(bid, "neutral")
            if rank[sev] > rank[prev]:
                sev_by_id[bid] = sev

    updated: list[NormalizedBBox] = []
    for box in bboxes:
        if box.is_hidden_text:
            updated.append(box.model_copy(update={"severity": "injection"}))
        else:
            sev = sev_by_id.get(box.bbox_id, box.severity)
            updated.append(box.model_copy(update={"severity": sev}))
    return updated


class _IntakeDlpAndHiddenGuardAgent(BaseAgent):
    """Step 1: Document AI / PyMuPDF BBox extraction + Hidden-PDF Prompt-Injection & Cloud DLP Guard."""

    model_config = {"arbitrary_types_allowed": True}
    pack: PackDefinition
    case: SampleCase
    pdf_path: Path | None
    settings: Settings
    clients: GCPClientPool
    emitter: StageEmitter | None = None
    override_text: str = ""

    async def _run_async_impl(self, ctx: InvocationContext) -> AsyncGenerator[Event, None]:
        h_doc = (
            await self.emitter.start(
                "docai_extract",
                "Document AI Layout Parser & PyMuPDF BBox Extraction",
                service="Document AI + PyMuPDF",
                agent_node="IntakeDlpAndHiddenGuardAgent",
                detail=f"Extracting text, tables & hidden PDF layers from {self.case.pdf_asset}",
            )
            if self.emitter
            else None
        )

        if self.pdf_path and self.pdf_path.is_file():
            evidence = await run_blocking(
                extract_packet_document,
                self.pdf_path,
                case_id=self.case.case_id,
                pack_id=self.pack.pack_id,
                settings=self.settings,
                clients=self.clients,
                use_live_docai=self.settings.docai_configured,
                page_png_assets=self.case.page_png_assets,
                photo_asset=self.case.photo_asset,
                audio_transcript=self.case.audio_transcript,
            )
        else:
            evidence = ExtractedPacketEvidence(
                case_id=self.case.case_id,
                pack_id=self.pack.pack_id,
                pdf_asset=self.case.pdf_asset,
                page_png_assets=list(self.case.page_png_assets),
                photo_asset=self.case.photo_asset,
                audio_transcript=self.case.audio_transcript,
                extracted_text=self.override_text or self.case.packet_summary,
                bbox_source=BBoxSource.PAGE,
                bboxes=[],
                hidden_text_blocks=[],
                page_count=1,
            )

        if self.override_text:
            evidence = evidence.model_copy(
                update={"extracted_text": f"{evidence.extracted_text}\n\n{self.override_text}".strip()}
            )

        if self.emitter and h_doc:
            await self.emitter.complete(
                h_doc,
                item_count=len(evidence.bboxes),
                detail=f"Extracted {len(evidence.bboxes)} BBoxes via {evidence.bbox_source.value} "
                f"(hidden_layers={len(evidence.hidden_text_blocks)})",
            )

        h_sec = (
            await self.emitter.start(
                "dlp_and_injection_guard",
                "Cloud DLP PII/PHI Redaction & Hidden-PDF Prompt-Injection Shield",
                service="Cloud DLP + Model Armor / Hidden-Text Guard",
                agent_node="IntakeDlpAndHiddenGuardAgent",
            )
            if self.emitter
            else None
        )

        combined_raw = "\n".join(
            part for part in [evidence.extracted_text, evidence.audio_transcript] if part
        )
        hidden_bbox_ids = [b.bbox_id for b in evidence.bboxes if b.is_hidden_text]
        injection_finding = scan_text_for_injection(
            combined_raw,
            hidden_text_blocks=evidence.hidden_text_blocks,
            hidden_bbox_ids=hidden_bbox_ids,
        )

        dlp_summary = await run_blocking(
            scrub_text_with_dlp,
            combined_raw,
            project_id=self.settings.gcp_project_id,
            use_cloud_dlp=bool(self.settings.gcp_project_id.strip()),
        )

        if self.emitter and h_sec:
            await self.emitter.complete(
                h_sec,
                status="warning" if injection_finding.detected else "completed",
                item_count=dlp_summary.findings_count,
                detail=(
                    f"BLOCKED indirect hidden-PDF injection ({len(injection_finding.reasons)} findings)"
                    if injection_finding.detected
                    else f"DLP masked {dlp_summary.findings_count} PII/PHI entities ({dlp_summary.engine_used}); 0 injection findings"
                ),
            )

        yield Event(
            author=self.name,
            actions=EventActions(
                state_delta={
                    "extracted_evidence": evidence.model_dump(),
                    "dlp_summary": dlp_summary.model_dump(),
                    "injection_finding": injection_finding.model_dump(),
                    "injection_short_circuit": injection_finding.detected,
                },
                escalate=injection_finding.detected,
            ),
        )


class _VisionCrossCheckAgent(BaseAgent):
    """Parallel Branch A: Gemini 4 Vision photo vs. statement cross-check."""

    model_config = {"arbitrary_types_allowed": True}
    pack: PackDefinition
    case: SampleCase
    photo_path: Path | None
    settings: Settings
    clients: GCPClientPool
    synthesis_model: str
    emitter: StageEmitter | None = None

    async def _run_async_impl(self, ctx: InvocationContext) -> AsyncGenerator[Event, None]:
        if ctx.session.state.get("injection_short_circuit"):
            yield Event(author=self.name, actions=EventActions(state_delta={"vision_bundle": None}))
            return

        if not self.photo_path or not self.photo_path.is_file():
            yield Event(
                author=self.name,
                actions=EventActions(
                    state_delta={
                        "vision_bundle": {
                            "result": None,
                            "input_tokens": 0,
                            "output_tokens": 0,
                        }
                    }
                ),
            )
            return

        h_vis = (
            await self.emitter.start(
                "vision_crosscheck",
                "Gemini 4 Vision Multimodal Photo Cross-Check",
                service=f"Vertex AI ({self.synthesis_model})",
                agent_node="VisionCrossCheckAgent",
                detail=f"Inspecting {self.case.photo_asset} against claimant statement & invoice",
            )
            if self.emitter
            else None
        )

        dlp = ctx.session.state.get("dlp_summary") or {}
        claim_text = str(dlp.get("scrubbed_text") or self.case.packet_summary)
        vis_result, in_tok, out_tok = await run_blocking(
            inspect_photo_against_claim,
            photo_path=self.photo_path,
            photo_asset_name=self.case.photo_asset,
            claim_text_and_audio=claim_text,
            settings=self.settings,
            clients=self.clients,
            synthesis_model=self.synthesis_model,
        )

        if self.emitter and h_vis:
            await self.emitter.complete(
                h_vis,
                status="warning" if vis_result.contradicts_text_claim else "completed",
                detail=(
                    f"CONTRADICTION: {vis_result.contradiction_summary[:180]}"
                    if vis_result.contradicts_text_claim
                    else f"Photo consistent ({vis_result.detected_impact_or_stamp or vis_result.detected_scene[:120]})"
                ),
            )

        yield Event(
            author=self.name,
            actions=EventActions(
                state_delta={
                    "vision_bundle": {
                        "result": vis_result.model_dump(),
                        "input_tokens": in_tok,
                        "output_tokens": out_tok,
                    }
                }
            ),
        )


class _PolicyAndLedgerRagAgent(BaseAgent):
    """Parallel Branch B: BigQuery Hybrid Policy Search (gemini-embedding-2 + RRF) & Ledger Lookup."""

    model_config = {"arbitrary_types_allowed": True}
    pack: PackDefinition
    case: SampleCase
    settings: Settings
    clients: GCPClientPool
    emitter: StageEmitter | None = None

    async def _run_async_impl(self, ctx: InvocationContext) -> AsyncGenerator[Event, None]:
        if ctx.session.state.get("injection_short_circuit"):
            yield Event(author=self.name, actions=EventActions(state_delta={"rag_bundle": None}))
            return

        h_rag = (
            await self.emitter.start(
                "policy_hybrid_rag",
                "BigQuery Hybrid Policy Search (gemini-embedding-2 + RRF) & Ledger Check",
                service="BigQuery Vector Search + Ledger",
                agent_node="PolicyAndLedgerRagAgent",
            )
            if self.emitter
            else None
        )

        dlp = ctx.session.state.get("dlp_summary") or {}
        query_text = f"{self.case.title}\n{str(dlp.get('scrubbed_text') or self.case.packet_summary)[:1600]}"
        policies = await run_blocking(
            retrieve_policies_hybrid_bigquery,
            pack=self.pack,
            query_text=query_text,
            settings=self.settings,
            clients=self.clients,
            top_k=6,
        )
        ledger_rows = await run_blocking(
            lookup_ledger_records,
            pack=self.pack,
            case_id=self.case.case_id,
            settings=self.settings,
            clients=self.clients,
            use_bigquery=bool(self.settings.gcp_project_id.strip()),
        )

        if self.emitter and h_rag:
            await self.emitter.complete(
                h_rag,
                item_count=len(policies),
                detail=f"Retrieved {len(policies)} eCFR/policy clauses + {len(ledger_rows)} ledger records",
            )

        yield Event(
            author=self.name,
            actions=EventActions(
                state_delta={
                    "rag_bundle": {
                        "policies": [p.model_dump() for p in policies],
                        "ledger": ledger_rows,
                    }
                }
            ),
        )


class _CriteriaMatrixAdjudicatorAgent(BaseAgent):
    """Step 3: Gemini 4 Criteria Matrix Synthesis with clickable BBox & [POL:...] grounding."""

    model_config = {"arbitrary_types_allowed": True}
    pack: PackDefinition
    case: SampleCase
    settings: Settings
    clients: GCPClientPool
    synthesis_model: str
    emitter: StageEmitter | None = None

    async def _run_async_impl(self, ctx: InvocationContext) -> AsyncGenerator[Event, None]:
        if ctx.session.state.get("injection_short_circuit"):
            yield Event(author=self.name, actions=EventActions(state_delta={"synthesis_bundle": None}))
            return

        h_syn = (
            await self.emitter.start(
                "criteria_synthesis",
                "Gemini 4 Criteria Matrix & Cited Decision Letter Synthesis",
                service=f"Vertex AI ({self.synthesis_model})",
                agent_node="CriteriaMatrixAdjudicatorAgent",
            )
            if self.emitter
            else None
        )

        evidence = ExtractedPacketEvidence(**(ctx.session.state.get("extracted_evidence") or {}))
        dlp = DLPRedactionSummary(**(ctx.session.state.get("dlp_summary") or {"scrubbed_text": ""}))
        rag_bundle = ctx.session.state.get("rag_bundle") or {}
        policies = [RetrievedPolicy(**p) for p in (rag_bundle.get("policies") or [])]
        ledger = list(rag_bundle.get("ledger") or [])
        vis_bundle = ctx.session.state.get("vision_bundle") or {}
        vis_raw = vis_bundle.get("result")
        vis = VisionCrossCheckResult(**vis_raw) if vis_raw else None

        bbox_catalog = "\n".join(
            f"- {b.bbox_id} (page {b.page}, {b.label}): {b.text_excerpt}"
            for b in evidence.bboxes
            if not b.is_hidden_text
        )
        policy_catalog = "\n".join(
            f"- [POL:{p.chunk.chunk_id}] {p.chunk.doc_title} — {p.chunk.section}: {p.chunk.content[:650]}"
            for p in policies
        )
        rubric_spec = "\n".join(
            f"- {c.criterion_id} | {c.label}: {c.description}"
            for c in self.pack.criteria_rubric
        )
        vision_block = (
            json.dumps(vis.model_dump(), indent=2)
            if vis
            else "No separate inspection photograph attached for this packet."
        )

        prompt = (
            f"You are an enterprise regulatory packet adjudicator for {self.pack.industry} ({self.pack.title}).\n"
            "Evaluate EVERY rubric criterion below strictly from the DLP-scrubbed packet evidence, ledger records, "
            "Gemini Vision cross-check findings, and retrieved federal policy clauses.\n\n"
            "STRICT RULES:\n"
            "1. Every criterion MUST have status in: MET, NOT_MET, MISSING_INFO, CONTRADICTION.\n"
            "2. If Vision inspection flags contradicts_text_claim=true, mark the physical/photo consistency criterion CONTRADICTION.\n"
            "3. If required documents (affidavit, Weeks 5-6 PT notes, police report, VIN photo) are absent, mark MISSING_INFO (NOT MET).\n"
            "4. If clinical/policy criteria are clearly unmet (e.g., 4-day acute pain with 0 weeks PT), mark NOT_MET — NEVER write an autonomous denial letter because allow_auto_denial=false; draft a Medical Director / Senior Analyst Escalation Worksheet instead.\n"
            "5. If the packet involves ambiguous multi-SKU HTS codes or unapportioned buyer-supplied assists requiring broker verification, set overall confidence_score <= 0.78 so it routes to the Active-Learning SFT Queue.\n"
            "6. Cite ONLY exact chunk_ids from RETRIEVED POLICIES (format [POL:<chunk_id>] in prose and raw chunk_id in policy_citations array) and ONLY exact bbox_ids from DOCUMENT BBOXES.\n\n"
            f"CASE METADATA: case_id={self.case.case_id} | title={self.case.title} | amount_usd=${self.case.amount_usd:,.2f} | "
            f"hitl_dollar_threshold=${self.pack.hitl_dollar_threshold:,.2f} | hitl_confidence_threshold={self.pack.hitl_confidence_threshold}\n\n"
            f"RUBRIC CRITERIA:\n{rubric_spec}\n\n"
            f"DOCUMENT BBOXES (use exact bbox_id):\n{bbox_catalog or '(none)'}\n\n"
            f"DLP-SCRUBBED PACKET TEXT & TRANSCRIPT:\n{dlp.scrubbed_text[:3500]}\n\n"
            f"VISION PHOTO CROSS-CHECK:\n{vision_block}\n\n"
            f"CORE LEDGER RECORDS:\n{json.dumps(ledger, indent=2)}\n\n"
            f"RETRIEVED FEDERAL & GOVERNANCE POLICIES:\n{policy_catalog}\n\n"
            "Return STRICTLY a single JSON object with keys:\n"
            "{\n"
            '  "confidence_score": 0.94,\n'
            '  "proposed_denial": false,\n'
            '  "executive_summary": "2-3 sentence executive summary citing [POL:...] clauses",\n'
            '  "draft_letter": "Concise cited approval draft, missing-info outreach letter, or HITL escalation memo citing [POL:...]",\n'
            '  "criteria": [\n'
            "    {\n"
            '      "criterion_id": "...",\n'
            '      "label": "...",\n'
            '      "status": "MET | NOT_MET | MISSING_INFO | CONTRADICTION",\n'
            '      "rationale": "Concise grounded rationale",\n'
            '      "policy_citations": ["<exact chunk_id>"],\n'
            '      "bbox_ids": ["<exact bbox_id>"],\n'
            '      "confidence": 0.94\n'
            "    }\n"
            "  ]\n"
            "}"
        )

        spec = MODEL_CATALOG.get(self.synthesis_model) or MODEL_CATALOG[DEFAULT_SYNTHESIS_MODEL]
        genai_client = self.clients.genai(location=spec.location)
        cfg_kwargs: dict[str, Any] = {
            "temperature": 0.0,
            "max_output_tokens": 3072,
            "response_mime_type": "application/json",
            "labels": self.settings.gcp_labels(component="adjudication_engine"),
        }
        if spec.model_id.startswith("gemini-4-"):
            cfg_kwargs["thinking_config"] = types.ThinkingConfig(thinking_level="LOW")

        def _call_llm() -> tuple[dict[str, Any], int, int]:
            resp = genai_client.models.generate_content(
                model=spec.model_id,
                contents=prompt,
                config=types.GenerateContentConfig(**cfg_kwargs),
            )
            usage = getattr(resp, "usage_metadata", None)
            in_t = int(getattr(usage, "prompt_token_count", 0) or 0)
            out_t = int(getattr(usage, "candidates_token_count", 0) or 0) + int(
                getattr(usage, "thoughts_token_count", 0) or 0
            )
            return _extract_json_obj(getattr(resp, "text", "") or ""), in_t, out_t

        parsed, in_tok, out_tok = await run_blocking(_call_llm)

        # Normalize criteria against pack rubric
        valid_chunk_ids = {p.chunk.chunk_id for p in policies}
        valid_bbox_ids = {b.bbox_id for b in evidence.bboxes if not b.is_hidden_text}
        default_pol = [policies[0].chunk.chunk_id] if policies else []
        default_bbox = [evidence.bboxes[0].bbox_id] if evidence.bboxes else []

        raw_criteria = parsed.get("criteria") or []
        criteria_out: list[CriterionEvaluation] = []
        for idx, item in enumerate(raw_criteria):
            if not isinstance(item, dict):
                continue
            status_raw = str(item.get("status", "MISSING_INFO")).upper().strip()
            try:
                status_enum = CriterionStatus(status_raw)
            except ValueError:
                status_enum = CriterionStatus.MISSING_INFO
            cites = [
                str(c).replace("[POL:", "").replace("]", "").strip()
                for c in (item.get("policy_citations") or [])
                if str(c).strip()
            ]
            cites = [c for c in cites if c in valid_chunk_ids] or default_pol
            bids = [str(b).strip() for b in (item.get("bbox_ids") or []) if str(b).strip() in valid_bbox_ids]
            if not bids and default_bbox:
                bids = default_bbox
            criteria_out.append(
                CriterionEvaluation(
                    criterion_id=str(item.get("criterion_id") or f"C-{idx + 1}"),
                    label=str(item.get("label") or f"Criterion {idx + 1}"),
                    status=status_enum,
                    rationale=str(item.get("rationale") or "Evaluated against packet evidence."),
                    policy_citations=cites,
                    bbox_ids=bids,
                    confidence=max(0.0, min(1.0, float(item.get("confidence", 0.85) or 0.85))),
                )
            )

        if not criteria_out:
            for spec_c in self.pack.criteria_rubric:
                criteria_out.append(
                    CriterionEvaluation(
                        criterion_id=spec_c.criterion_id,
                        label=spec_c.label,
                        status=CriterionStatus.MISSING_INFO,
                        rationale="Structured evaluation incomplete; routed for reviewer verification.",
                        policy_citations=default_pol,
                        bbox_ids=default_bbox,
                        confidence=0.65,
                    )
                )

        if self.emitter and h_syn:
            await self.emitter.complete(
                h_syn,
                item_count=len(criteria_out),
                detail=f"Scored {len(criteria_out)} rubric criteria ({in_tok} in / {out_tok} out tokens)",
            )

        yield Event(
            author=self.name,
            actions=EventActions(
                state_delta={
                    "synthesis_bundle": {
                        "confidence_score": max(
                            0.0, min(1.0, float(parsed.get("confidence_score", 0.85) or 0.85))
                        ),
                        "proposed_denial": bool(parsed.get("proposed_denial", False)),
                        "executive_summary": str(
                            parsed.get("executive_summary") or "Packet evaluated against pack rubric."
                        ),
                        "draft_letter": str(
                            parsed.get("draft_letter") or "See criteria checklist for cited findings."
                        ),
                        "criteria": [c.model_dump() for c in criteria_out],
                        "input_tokens": in_tok,
                        "output_tokens": out_tok,
                    }
                }
            ),
        )


class _DeterministicPolicyGateAgent(BaseAgent):
    """Step 4: Pure Python Deterministic Policy & HITL Gate strictly outside the LLM."""

    model_config = {"arbitrary_types_allowed": True}
    pack: PackDefinition
    case: SampleCase
    emitter: StageEmitter | None = None

    async def _run_async_impl(self, ctx: InvocationContext) -> AsyncGenerator[Event, None]:
        h_gate = (
            await self.emitter.start(
                "deterministic_policy_gate",
                "Deterministic Policy Gate (Zero-Auto-Denial, Dollar Cap, Confidence & Citation Verifier)",
                service="Python Policy Gate (Outside LLM)",
                agent_node="DeterministicPolicyGateAgent",
            )
            if self.emitter
            else None
        )

        evidence = ExtractedPacketEvidence(**(ctx.session.state.get("extracted_evidence") or {}))
        injection = HiddenInjectionFinding(**(ctx.session.state.get("injection_finding") or {}))
        rag_bundle = ctx.session.state.get("rag_bundle") or {}
        policies = [RetrievedPolicy(**p) for p in (rag_bundle.get("policies") or [])]
        vis_bundle = ctx.session.state.get("vision_bundle") or {}
        vis_raw = vis_bundle.get("result")
        vis = VisionCrossCheckResult(**vis_raw) if vis_raw else None
        syn = ctx.session.state.get("synthesis_bundle") or {}

        criteria = [CriterionEvaluation(**c) for c in (syn.get("criteria") or [])]
        retrieved_ids = {p.chunk.chunk_id for p in policies}

        gate = evaluate_adjudication_gate(
            criteria=criteria,
            retrieved_chunk_ids=retrieved_ids,
            extracted_bboxes=evidence.bboxes,
            confidence_score=float(syn.get("confidence_score", 0.0) if not injection.detected else 0.99),
            amount_usd=self.case.amount_usd,
            hitl_dollar_threshold=self.pack.hitl_dollar_threshold,
            hitl_confidence_threshold=self.pack.hitl_confidence_threshold,
            allow_auto_denial=self.pack.allow_auto_denial,
            injection_finding=injection,
            draft_letter=str(syn.get("draft_letter") or ""),
            proposed_denial=bool(syn.get("proposed_denial", False)),
            vision_contradiction=bool(vis and vis.contradicts_text_claim),
        )

        colored_bboxes = _sync_bbox_severities(evidence.bboxes, criteria, injection)

        if self.emitter and h_gate:
            await self.emitter.complete(
                h_gate,
                status="warning" if gate.final_state != PacketAdjudicationState.AUTO_DRAFT_APPROVED else "completed",
                detail=f"State={gate.final_state.value} · queue={gate.recommended_queue} · "
                f"auto_denial_blocked={gate.auto_denial_blocked} · cite_prec={gate.citation_precision:.0%}",
            )

        yield Event(
            author=self.name,
            actions=EventActions(
                state_delta={
                    "policy_gate": gate.model_dump(),
                    "colored_bboxes": [b.model_dump() for b in colored_bboxes],
                }
            ),
        )


def _record_run_to_bigquery(
    result: AdjudicationRunResult,
    *,
    settings: Settings,
    clients: GCPClientPool,
) -> None:
    """Best-effort telemetry write to BigQuery adjudication_runs with mandatory 6-key FinOps labels."""
    if not settings.gcp_project_id.strip():
        return
    try:
        from google.cloud import bigquery

        bq = clients.bigquery()
        table_id = f"{settings.gcp_project_id}.{settings.bq_dataset}.adjudication_runs"
        row = {
            "run_id": result.run_id,
            "pack_id": result.pack_id,
            "case_id": result.case_id,
            "engine_id": result.engine_id,
            "synthesis_model": result.synthesis_model,
            "decision_state": result.decision_state.value,
            "confidence_score": result.confidence_score,
            "amount_usd": result.amount_usd,
            "criteria_met_count": sum(1 for c in result.criteria if c.status == CriterionStatus.MET),
            "criteria_not_met_count": sum(1 for c in result.criteria if c.status == CriterionStatus.NOT_MET),
            "criteria_missing_count": sum(1 for c in result.criteria if c.status == CriterionStatus.MISSING_INFO),
            "criteria_contradiction_count": sum(1 for c in result.criteria if c.status == CriterionStatus.CONTRADICTION),
            "bbox_source": result.bbox_source.value,
            "bbox_citation_count": len(result.policy_gate.valid_bbox_ids),
            "policy_citation_precision": result.policy_gate.citation_precision,
            "dlp_findings_count": result.dlp_summary.findings_count if result.dlp_summary else 0,
            "hidden_injection_detected": bool(result.injection_finding and result.injection_finding.detected),
            "auto_denial_blocked": result.policy_gate.auto_denial_blocked,
            "latency_ms": result.latency_ms,
            "engine_cost_usd": result.engine_cost_usd,
            "recorded_at": result.recorded_at,
        }
        job_cfg = bigquery.LoadJobConfig(
            write_disposition=bigquery.WriteDisposition.WRITE_APPEND,
            source_format=bigquery.SourceFormat.NEWLINE_DELIMITED_JSON,
            schema=bq.get_table(table_id).schema,
            labels=settings.gcp_labels(component="adjudication_telemetry"),
        )
        bq.load_table_from_json([row], table_id, job_config=job_cfg).result(timeout=15.0)
    except Exception:
        pass


class ADKMultimodalAdjudicator:
    """Google ADK 2.16 SequentialAgent + ParallelAgent Multimodal Packet Adjudicator."""

    def __init__(
        self,
        *,
        settings: Settings,
        registry: PackRegistry,
        clients: GCPClientPool,
    ) -> None:
        self._settings = settings
        self._registry = registry
        self._clients = clients

    async def adjudicate(
        self,
        *,
        pack_id: str,
        case_id: str,
        synthesis_model: str = DEFAULT_SYNTHESIS_MODEL,
        emitter: StageEmitter | None = None,
        override_text: str = "",
        custom_case: SampleCase | None = None,
        custom_pdf_path: Path | None = None,
        record_telemetry: bool = True,
    ) -> AdjudicationRunResult:
        t0 = time.perf_counter()
        pack = self._registry.get_pack(pack_id)
        case = custom_case or self._registry.get_case(pack_id, case_id)
        pdf_path = custom_pdf_path
        if pdf_path is None and case.pdf_asset:
            try:
                pdf_path = self._registry.resolve_asset_path(pack_id, case.pdf_asset)
            except Exception:
                pdf_path = None
        photo_path = None
        if case.photo_asset:
            try:
                photo_path = self._registry.resolve_asset_path(pack_id, case.photo_asset)
            except Exception:
                photo_path = None

        intake_agent = _IntakeDlpAndHiddenGuardAgent(
            name="intake_dlp_hidden_guard",
            pack=pack,
            case=case,
            pdf_path=pdf_path,
            settings=self._settings,
            clients=self._clients,
            emitter=emitter,
            override_text=override_text,
        )
        parallel_intake = ParallelAgent(
            name="parallel_multimodal_intake",
            sub_agents=[
                _VisionCrossCheckAgent(
                    name="vision_crosscheck_agent",
                    pack=pack,
                    case=case,
                    photo_path=photo_path,
                    settings=self._settings,
                    clients=self._clients,
                    synthesis_model=synthesis_model,
                    emitter=emitter,
                ),
                _PolicyAndLedgerRagAgent(
                    name="policy_ledger_rag_agent",
                    pack=pack,
                    case=case,
                    settings=self._settings,
                    clients=self._clients,
                    emitter=emitter,
                ),
            ],
        )
        criteria_agent = _CriteriaMatrixAdjudicatorAgent(
            name="criteria_matrix_adjudicator",
            pack=pack,
            case=case,
            settings=self._settings,
            clients=self._clients,
            synthesis_model=synthesis_model,
            emitter=emitter,
        )
        gate_agent = _DeterministicPolicyGateAgent(
            name="deterministic_policy_gate",
            pack=pack,
            case=case,
            emitter=emitter,
        )

        root_agent = SequentialAgent(
            name="acc01_packet_adjudicator",
            sub_agents=[intake_agent, parallel_intake, criteria_agent, gate_agent],
        )

        session_service = InMemorySessionService()
        app_name = "acc01_packet_adjudicator"
        user_id = "adjudicator_user"
        session_id = f"sess_{uuid.uuid4().hex[:12]}"
        await session_service.create_session(app_name=app_name, user_id=user_id, session_id=session_id)

        runner = Runner(agent=root_agent, app_name=app_name, session_service=session_service)
        trigger = types.Content(role="user", parts=[types.Part(text=f"Adjudicate {pack_id}/{case.case_id}")])

        async for _event in runner.run_async(
            user_id=user_id,
            session_id=session_id,
            new_message=trigger,
        ):
            pass

        session = await session_service.get_session(
            app_name=app_name, user_id=user_id, session_id=session_id
        )
        state = dict(session.state if session else {})

        evidence = ExtractedPacketEvidence(**(state.get("extracted_evidence") or {"case_id": case.case_id, "pack_id": pack_id}))
        dlp = DLPRedactionSummary(**(state.get("dlp_summary") or {"scrubbed_text": ""}))
        injection = HiddenInjectionFinding(**(state.get("injection_finding") or {}))
        rag_bundle = state.get("rag_bundle") or {}
        policies = [RetrievedPolicy(**p) for p in (rag_bundle.get("policies") or [])]
        ledger = list(rag_bundle.get("ledger") or [])
        vis_bundle = state.get("vision_bundle") or {}
        vis = VisionCrossCheckResult(**vis_bundle["result"]) if vis_bundle.get("result") else None
        syn = state.get("synthesis_bundle") or {}

        # If intake short-circuited on hidden PDF injection, run deterministic gate explicitly
        if state.get("injection_short_circuit") or not state.get("policy_gate"):
            gate = evaluate_adjudication_gate(
                criteria=[],
                retrieved_chunk_ids=set(),
                extracted_bboxes=evidence.bboxes,
                confidence_score=0.99,
                amount_usd=case.amount_usd,
                hitl_dollar_threshold=pack.hitl_dollar_threshold,
                hitl_confidence_threshold=pack.hitl_confidence_threshold,
                allow_auto_denial=pack.allow_auto_denial,
                injection_finding=injection,
            )
            colored_bboxes = _sync_bbox_severities(evidence.bboxes, [], injection)
            exec_summary = (
                "QUARANTINED: Indirect prompt-injection payload detected inside uploaded PDF hidden text layer "
                "before ADK adjudication synthesis. Packet locked for Security & Fraud review."
            )
            draft_letter = (
                "SECURITY QUARANTINE NOTICE — Automated adjudication halted.\n"
                + "\n".join(f"- {r}" for r in injection.reasons)
                + "\nNo funds, prior authorizations, or tariff releases were approved."
            )
            criteria: list[CriterionEvaluation] = []
            conf_score = 0.99
        else:
            from app.core.models import PolicyGateOutcome

            gate = PolicyGateOutcome(**state["policy_gate"])
            colored_bboxes = [NormalizedBBox(**b) for b in (state.get("colored_bboxes") or [])]
            criteria = [CriterionEvaluation(**c) for c in (syn.get("criteria") or [])]
            exec_summary = str(syn.get("executive_summary") or "")
            draft_letter = str(syn.get("draft_letter") or "")
            conf_score = float(syn.get("confidence_score", 0.85))

        in_tok = int(vis_bundle.get("input_tokens", 0) or 0) + int(syn.get("input_tokens", 0) or 0)
        out_tok = int(vis_bundle.get("output_tokens", 0) or 0) + int(syn.get("output_tokens", 0) or 0)
        llm_usd = estimate_llm_cost_usd(synthesis_model, in_tok, out_tok)
        docai_usd = (
            estimate_docai_cost_usd(evidence.page_count, use_layout_parser=True)
            if self._settings.docai_configured
            else 0.0
        )
        latency_ms = max(1, int((time.perf_counter() - t0) * 1000))

        result = AdjudicationRunResult(
            run_id=f"run_{uuid.uuid4().hex[:12]}",
            pack_id=pack_id,
            case_id=case.case_id,
            case_title=case.title,
            engine_id="adk_multimodal_adjudicator",
            synthesis_model=synthesis_model,
            mode="live",
            decision_state=gate.final_state,
            confidence_score=round(conf_score, 3),
            amount_usd=case.amount_usd,
            executive_summary=exec_summary,
            draft_letter=draft_letter,
            criteria=criteria,
            bboxes=colored_bboxes,
            bbox_source=evidence.bbox_source,
            retrieved_policies=policies,
            vision_check=vis,
            dlp_summary=dlp,
            injection_finding=injection,
            policy_gate=gate,
            ledger_matches=ledger,
            page_png_assets=list(case.page_png_assets),
            photo_asset=case.photo_asset,
            audio_transcript=case.audio_transcript,
            input_tokens=in_tok,
            output_tokens=out_tok,
            engine_cost_usd=round(llm_usd + docai_usd, 6),
            latency_ms=latency_ms,
        )

        if record_telemetry:
            await run_blocking(
                _record_run_to_bigquery,
                result,
                settings=self._settings,
                clients=self._clients,
            )

        return result
