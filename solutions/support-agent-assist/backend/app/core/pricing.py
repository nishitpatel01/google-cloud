"""Per-session Vertex AI / Vision cost estimator & Tier-1 vs. Tier-2 Monthly TCO/ROI modeler."""

from __future__ import annotations

from typing import Any

from app.core.config import DEFAULT_SYNTHESIS_MODEL, MODEL_CATALOG, TCO_MODEL_IDS


def estimate_llm_cost_usd(model_id: str, input_tokens: int, output_tokens: int) -> float:
    """Compute exact USD cost for a model call from catalog per-1M rates."""
    spec = MODEL_CATALOG.get(model_id) or MODEL_CATALOG[DEFAULT_SYNTHESIS_MODEL]
    in_tok = max(0, int(input_tokens))
    out_tok = max(0, int(output_tokens))
    usd = (in_tok / 1_000_000.0) * spec.input_cost_per_1m_usd + (
        out_tok / 1_000_000.0
    ) * spec.output_cost_per_1m_usd
    return round(usd, 6)


def estimate_monthly_tco(
    *,
    monthly_sessions: int = 10_000,
    synthesis_model: str = DEFAULT_SYNTHESIS_MODEL,
    manual_ticket_cost_usd: float = 16.0,
    deflection_rate: float = 0.45,
    aht_reduction_rate: float = 0.35,
    vision_share: float = 0.20,
    enable_tier2_ccai: bool = True,
) -> dict[str, Any]:
    """Model transparent Tier-1 Serverless vs. Tier-2 Enterprise Monthly GCP TCO & Support ROI."""
    if synthesis_model not in TCO_MODEL_IDS:
        raise ValueError(
            f"Unsupported TCO model {synthesis_model!r}; expected one of {', '.join(TCO_MODEL_IDS)}"
        )

    sessions = max(100, min(500_000, int(monthly_sessions)))
    spec = MODEL_CATALOG[synthesis_model]
    defl = max(0.05, min(0.85, float(deflection_rate)))
    aht = max(0.05, min(0.75, float(aht_reduction_rate)))
    v_share = max(0.0, min(1.0, float(vision_share)))

    # Typical omnichannel 5-turn support or adaptive coaching session:
    # ~7,500 input tokens (KB chunks + transcript + optional ~1,200 vision tokens) & ~1,400 output tokens
    avg_in_tokens = int(7_500 + v_share * 1_200)
    avg_out_tokens = 1_400
    ai_reasoning_usd = round(
        sessions
        * (
            (avg_in_tokens / 1_000_000.0) * spec.input_cost_per_1m_usd
            + (avg_out_tokens / 1_000_000.0) * spec.output_cost_per_1m_usd
        ),
        2,
    )

    # Tier-1 Serverless: BigQuery Hybrid RRF + Firestore threads/mastery + Cloud Run scale-to-zero + DLP/Model Armor
    t1_kb_data_usd = round(1.50 + (sessions / 1000.0) * 1.45, 2)
    t1_runtime_guard_usd = round(1.25 + (sessions / 1000.0) * 1.85, 2)
    t1_total_usd = round(ai_reasoning_usd + t1_kb_data_usd + t1_runtime_guard_usd, 2)

    # Tier-2 Enterprise: Warm Cloud Run (min-instances=1) + Vertex AI Search Enterprise + CCAI/Memory Bank + Cloud IAP
    t2_kb_data_usd = round(55.0 + (sessions / 1000.0) * 3.80, 2)
    t2_runtime_guard_usd = round(
        (240.0 if enable_tier2_ccai else 85.0) + (sessions / 1000.0) * 4.50,
        2,
    )
    t2_total_usd = round(ai_reasoning_usd + t2_kb_data_usd + t2_runtime_guard_usd, 2)

    # Executive ROI: deflected L1 tickets + AHT savings on escalated warm-handoff tickets
    manual_baseline_usd = round(sessions * manual_ticket_cost_usd, 2)
    deflected_tickets = int(round(sessions * defl))
    escalated_tickets = sessions - deflected_tickets
    gross_monthly_savings_usd = round(
        deflected_tickets * manual_ticket_cost_usd
        + escalated_tickets * manual_ticket_cost_usd * aht,
        2,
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
        "monthly_sessions": sessions,
        "manual_ticket_cost_usd": manual_ticket_cost_usd,
        "manual_baseline_monthly_usd": manual_baseline_usd,
        "deflection_rate": defl,
        "aht_reduction_rate": aht,
        "deflected_tickets_monthly": deflected_tickets,
        "escalated_tickets_monthly": escalated_tickets,
        "gross_monthly_savings_usd": gross_monthly_savings_usd,
        "tier1_serverless": {
            "label": "Tier 1 · Serverless Support & Coach (BQ Hybrid RRF + Firestore + Cloud Run)",
            "ai_reasoning_usd": ai_reasoning_usd,
            "data_and_kb_usd": t1_kb_data_usd,
            "runtime_and_guardrails_usd": t1_runtime_guard_usd,
            "total_monthly_usd": t1_total_usd,
            "effective_cost_per_session_usd": round(t1_total_usd / sessions, 4),
            "annual_net_savings_usd": t1_annual_net_savings_usd,
            "roi_multiple": t1_roi_x,
        },
        "tier2_enterprise": {
            "label": "Tier 2 · Enterprise Contact Center (Warm Run + Vertex AI Search + CCAI + IAP)",
            "ai_reasoning_usd": ai_reasoning_usd,
            "data_and_kb_usd": t2_kb_data_usd,
            "runtime_and_guardrails_usd": t2_runtime_guard_usd,
            "total_monthly_usd": t2_total_usd,
            "effective_cost_per_session_usd": round(t2_total_usd / sessions, 4),
            "annual_net_savings_usd": t2_annual_net_savings_usd,
            "roi_multiple": t2_roi_x,
        },
    }
