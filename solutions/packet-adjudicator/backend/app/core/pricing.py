"""Per-packet Vertex AI / Document AI cost estimator, Tier-1/Tier-2 Monthly TCO & SFT Pareto modeler."""

from __future__ import annotations

from typing import Any

from app.core.config import DEFAULT_SYNTHESIS_MODEL, MODEL_CATALOG, TCO_MODEL_IDS

# Document AI Layout Parser / OCR blended per-page list price (USD per page)
DOCAI_LAYOUT_USD_PER_PAGE = 0.010
DOCAI_OCR_USD_PER_PAGE = 0.0015


def estimate_llm_cost_usd(model_id: str, input_tokens: int, output_tokens: int) -> float:
    """Compute exact USD cost for a model call from catalog per-1M rates."""
    spec = MODEL_CATALOG.get(model_id) or MODEL_CATALOG[DEFAULT_SYNTHESIS_MODEL]
    in_tok = max(0, int(input_tokens))
    out_tok = max(0, int(output_tokens))
    usd = (in_tok / 1_000_000.0) * spec.input_cost_per_1m_usd + (
        out_tok / 1_000_000.0
    ) * spec.output_cost_per_1m_usd
    return round(usd, 6)


def estimate_docai_cost_usd(pages: int, *, use_layout_parser: bool = True) -> float:
    """Estimate Document AI processing cost for a packet."""
    rate = DOCAI_LAYOUT_USD_PER_PAGE if use_layout_parser else DOCAI_OCR_USD_PER_PAGE
    return round(max(0, int(pages)) * rate, 6)


def build_sft_pareto_curve(golden_examples_count: int = 120) -> list[dict[str, Any]]:
    """Return Accuracy vs. Cost per 1,000 Packets Pareto points for the Active-Learning SFT Factory."""
    boost = min(0.035, max(0.0, (golden_examples_count - 40) * 0.00025))
    return [
        {
            "id": "zero_shot_flash",
            "label": "Zero-Shot Gemini 2.5 Flash",
            "accuracy_pct": 81.5,
            "cost_per_1k_docs_usd": 8.60,
            "tier": "baseline",
        },
        {
            "id": "sft_tuned_flash",
            "label": f"SFT-Tuned Flash ({golden_examples_count} Golden Examples)",
            "accuracy_pct": round(min(97.2, 93.8 + boost * 100), 1),
            "cost_per_1k_docs_usd": 11.40,
            "tier": "sft_distilled",
        },
        {
            "id": "gemini_4_hydrogen",
            "label": "Gemini 4 Hydrogen (Default Flagship)",
            "accuracy_pct": 96.4,
            "cost_per_1k_docs_usd": 33.00,
            "tier": "flagship",
        },
        {
            "id": "gemini_4_carbon",
            "label": "Gemini 4 Carbon (Frontier Reasoning)",
            "accuracy_pct": 97.9,
            "cost_per_1k_docs_usd": 88.00,
            "tier": "frontier",
        },
        {
            "id": "claude_opus_5_5",
            "label": "Claude Opus 5.5 (Cross-Family Frontier)",
            "accuracy_pct": 97.6,
            "cost_per_1k_docs_usd": 110.00,
            "tier": "frontier",
        },
    ]


def estimate_monthly_tco(
    *,
    monthly_packets: int = 5_000,
    synthesis_model: str = DEFAULT_SYNTHESIS_MODEL,
    manual_case_cost_usd: float = 28.0,
    avg_pages_per_packet: int = 6,
    straight_through_rate: float = 0.58,
    exception_time_savings_rate: float = 0.65,
    use_docai_layout: bool = True,
    enable_tier2_fhir_iap: bool = True,
) -> dict[str, Any]:
    """Model transparent Tier-1 Serverless vs. Tier-2 Enterprise Monthly GCP TCO & Adjudication ROI."""
    if synthesis_model not in TCO_MODEL_IDS:
        raise ValueError(
            f"Unsupported TCO model {synthesis_model!r}; expected one of {', '.join(TCO_MODEL_IDS)}"
        )

    packets = max(100, min(500_000, int(monthly_packets)))
    pages = max(1, min(50, int(avg_pages_per_packet)))
    spec = MODEL_CATALOG[synthesis_model]
    stp = max(0.10, min(0.85, float(straight_through_rate)))
    exc_save = max(0.15, min(0.85, float(exception_time_savings_rate)))

    # Typical 6-page multimodal packet + policy RAG + criteria matrix: ~12k input tokens, ~2k output tokens
    avg_in_tokens = int(7_200 + pages * 800)
    avg_out_tokens = 2_000
    ai_reasoning_usd = round(
        packets
        * (
            (avg_in_tokens / 1_000_000.0) * spec.input_cost_per_1m_usd
            + (avg_out_tokens / 1_000_000.0) * spec.output_cost_per_1m_usd
        ),
        2,
    )

    # Document AI Layout Parser / OCR cost
    docai_rate = DOCAI_LAYOUT_USD_PER_PAGE if use_docai_layout else DOCAI_OCR_USD_PER_PAGE
    docai_monthly_usd = round(packets * pages * docai_rate, 2)

    # Tier-1 Serverless: BigQuery Policy RAG + Firestore + GCS + Cloud Run scale-to-zero + DLP + Model Armor
    t1_infra_guard_usd = round(2.00 + (packets / 1000.0) * 3.10, 2)
    t1_total_usd = round(ai_reasoning_usd + docai_monthly_usd + t1_infra_guard_usd, 2)

    # Tier-2 Enterprise: Warm Cloud Run (min-instances=1) + Cloud Healthcare FHIR R4 + ALB/IAP + SFT/Eval cadence
    t2_enterprise_addon_usd = round(
        (175.0 if enable_tier2_fhir_iap else 70.0) + (packets / 1000.0) * 5.20,
        2,
    )
    t2_total_usd = round(ai_reasoning_usd + docai_monthly_usd + t2_enterprise_addon_usd, 2)

    # Executive ROI: straight-through drafted packets + accelerated human exception review
    manual_baseline_usd = round(packets * manual_case_cost_usd, 2)
    stp_packets = int(round(packets * stp))
    hitl_packets = packets - stp_packets
    # Even STP packets receive light spot-audit (90% labor saved); HITL packets save `exc_save` of analyst time
    gross_monthly_savings_usd = round(
        stp_packets * manual_case_cost_usd * 0.90
        + hitl_packets * manual_case_cost_usd * exc_save,
        2,
    )
    blended_human_exception_usd = round(manual_baseline_usd - gross_monthly_savings_usd, 2)
    blended_cost_per_packet_usd = round((t1_total_usd + blended_human_exception_usd) / packets, 2)
    cost_reduction_pct = round(
        max(0.0, (manual_case_cost_usd - blended_cost_per_packet_usd) / max(manual_case_cost_usd, 0.01) * 100.0),
        1,
    )

    t1_annual_net_savings_usd = round(max(0.0, (gross_monthly_savings_usd - t1_total_usd) * 12.0), 2)
    t2_annual_net_savings_usd = round(max(0.0, (gross_monthly_savings_usd - t2_total_usd) * 12.0), 2)
    t1_roi_x = round(gross_monthly_savings_usd / max(t1_total_usd, 0.01), 1)
    t2_roi_x = round(gross_monthly_savings_usd / max(t2_total_usd, 0.01), 1)

    return {
        "synthesis_model": synthesis_model,
        "display_name": spec.display_name,
        "provider": spec.provider,
        "location": spec.location,
        "input_cost_per_1m_usd": spec.input_cost_per_1m_usd,
        "output_cost_per_1m_usd": spec.output_cost_per_1m_usd,
        "monthly_packets": packets,
        "avg_pages_per_packet": pages,
        "manual_case_cost_usd": manual_case_cost_usd,
        "manual_baseline_monthly_usd": manual_baseline_usd,
        "straight_through_rate": stp,
        "exception_time_savings_rate": exc_save,
        "stp_packets_monthly": stp_packets,
        "hitl_packets_monthly": hitl_packets,
        "gross_monthly_savings_usd": gross_monthly_savings_usd,
        "blended_cost_per_packet_usd": blended_cost_per_packet_usd,
        "cost_reduction_pct": cost_reduction_pct,
        "sft_pareto_curve": build_sft_pareto_curve(),
        "tier1_serverless": {
            "label": "Tier 1 · Serverless Adjudicator (Cloud Run + DocAI + BQ Vector + Firestore + DLP/Model Armor)",
            "ai_reasoning_usd": ai_reasoning_usd,
            "docai_extraction_usd": docai_monthly_usd,
            "infra_and_guardrails_usd": t1_infra_guard_usd,
            "total_monthly_usd": t1_total_usd,
            "effective_cost_per_packet_usd": round(t1_total_usd / packets, 4),
            "annual_net_savings_usd": t1_annual_net_savings_usd,
            "roi_multiple": t1_roi_x,
        },
        "tier2_enterprise": {
            "label": "Tier 2 · Enterprise Adjudication (Warm Run + Healthcare FHIR R4 + ALB/IAP + SFT/Eval)",
            "ai_reasoning_usd": ai_reasoning_usd,
            "docai_extraction_usd": docai_monthly_usd,
            "infra_and_guardrails_usd": t2_enterprise_addon_usd,
            "total_monthly_usd": t2_total_usd,
            "effective_cost_per_packet_usd": round(t2_total_usd / packets, 4),
            "annual_net_savings_usd": t2_annual_net_savings_usd,
            "roi_multiple": t2_roi_x,
        },
    }
