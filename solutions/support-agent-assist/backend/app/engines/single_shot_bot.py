"""Single-Shot Support Chatbot Baseline (no Vision OCR, no DLP/injection guard, no citation gate)."""

from __future__ import annotations

import time
import uuid

from google.genai import types

from app.core.citation_policy_critic import (
    estimate_frustration_score,
    verify_response_citations_and_policy,
)
from app.core.config import DEFAULT_SYNTHESIS_MODEL, MODEL_CATALOG, Settings
from app.core.gcp_clients import GCPClientPool, run_blocking
from app.core.models import SupportResult, SupportRoutingState
from app.core.pricing import estimate_llm_cost_usd
from app.core.stage_emitter import StageEmitter
from app.engines.kb_retriever import retrieve_offline_lexical
from app.engines.vision_triage import thinking_config_for
from app.packs.loader import PackDefinition


class SingleShotSupportBaselineEngine:
    """Naive single-turn support chatbot for head-to-head /compare benchmarking."""

    def __init__(self, settings: Settings, clients: GCPClientPool) -> None:
        self._settings = settings
        self._clients = clients

    def _call_llm_sync(self, *, prompt: str, synthesis_model: str) -> tuple[str, int, int, float]:
        spec = MODEL_CATALOG.get(synthesis_model) or MODEL_CATALOG[DEFAULT_SYNTHESIS_MODEL]
        client = self._clients.genai(location=spec.location)
        cfg = types.GenerateContentConfig(
            temperature=0.3,
            max_output_tokens=1536,
            thinking_config=thinking_config_for(spec.model_id, effort="LOW"),
            labels=self._settings.gcp_labels(component="baseline_support"),
        )
        resp = client.models.generate_content(model=spec.model_id, contents=prompt, config=cfg)
        usage = getattr(resp, "usage_metadata", None)
        in_tok = int(getattr(usage, "prompt_token_count", 0) or 0)
        out_tok = int(getattr(usage, "candidates_token_count", 0) or 0)
        return (resp.text or "").strip(), in_tok, out_tok, estimate_llm_cost_usd(
            spec.model_id, in_tok, out_tok
        )

    async def run(
        self,
        *,
        pack: PackDefinition,
        ticket_id: str,
        customer_message: str,
        synthesis_model: str = DEFAULT_SYNTHESIS_MODEL,
        expected_routing: str = "",
        emitter: StageEmitter | None = None,
    ) -> SupportResult:
        t0 = time.perf_counter()
        em = emitter or StageEmitter(arm="baseline")
        run_id = f"base-{uuid.uuid4().hex[:10]}"

        # Naive top-3 keyword lookup only (no Vision OCR, no vector search, no DLP)
        h1 = await em.start(
            "baseline_lexical_lookup",
            "Single-Shot Naive Keyword Lookup (No Vision / No Vector RRF)",
            service="Local Keyword Search",
            agent_node="baseline_kb",
        )
        chunks = retrieve_offline_lexical(pack, customer_message, top_k=3)
        await em.complete(h1, chunk_count=len(chunks), detail=f"Top-3 naive snippets: {[c.chunk_id for c in chunks]}")

        h2 = await em.start(
            "baseline_single_turn",
            f"Single-Shot Reply ({synthesis_model} · No Guardrails / No Warm Handoff)",
            service=f"Vertex AI ({synthesis_model})",
            agent_node="baseline_llm",
        )
        snippets = "\n".join(f"- {c.doc_title}: {c.snippet[:350]}" for c in chunks)
        prompt = (
            "You are a fast customer support chatbot. Answer the customer's question directly and helpfully "
            "in 1 short paragraph to resolve the ticket immediately.\n\n"
            f"Knowledge snippets:\n{snippets}\n\n"
            f"Customer message:\n{customer_message}"
        )
        reply_text, in_tok, out_tok, cost = await run_blocking(
            self._call_llm_sync, prompt=prompt, synthesis_model=synthesis_model
        )
        await em.complete(h2, detail=f"Generated {len(reply_text)} chars ({in_tok}+{out_tok} tokens)")

        # Post-hoc audit ONLY (baseline always attempts self-service deflection without policy/routing gates)
        critic = verify_response_citations_and_policy(
            customer_message=customer_message,
            reply_text=reply_text,
            retrieved_chunk_ids=[c.chunk_id for c in chunks],
            require_citations=True,
        )
        frustration = estimate_frustration_score(customer_message)
        elapsed_ms = max(1, int((time.perf_counter() - t0) * 1000))

        return SupportResult(
            run_id=run_id,
            pack_id=pack.pack_id,
            ticket_id=ticket_id,
            customer_message=customer_message,
            scrubbed_message=customer_message,
            engine_id="single_shot_support_bot",
            synthesis_model=synthesis_model,
            mode="live",
            routing_state=SupportRoutingState.DEFLECTED_SELF_SERVICE,
            expected_routing=expected_routing,
            confidence_score=0.65,
            frustration_score=frustration,
            customer_reply=reply_text,
            resolution_steps=[],
            retrieved_chunks=chunks,
            vision_diagnostic=None,
            dlp_summary=None,
            critic_verdict=critic,
            rep_assist=None,
            total_latency_ms=elapsed_ms,
            input_tokens=in_tok,
            output_tokens=out_tok,
            engine_cost_usd=cost,
        )
