"""Per-query AI/BigQuery cost accounting and Tier-1 vs. Tier-2 Monthly GCP TCO/ROI modeler."""

from __future__ import annotations

from app.core.config import DEFAULT_SYNTHESIS_MODEL, MODEL_CATALOG
from app.core.models import TierTCOEstimate

# BigQuery on-demand scan rate: $6.25 per TiB (first 1 TiB/mo free tier ignored in conservative unit cost)
BQ_USD_PER_TIB = 6.25
BYTES_PER_TIB = 1024**4

# Conservative average token & scan footprint for a 1.5-iteration self-correcting LoopAgent query
AVG_INPUT_TOKENS_PER_QUERY = 12_000
AVG_OUTPUT_TOKENS_PER_QUERY = 2_200
AVG_SCAN_BYTES_PER_QUERY = 25 * 1024 * 1024  # 25 MiB per BigLake/BQ analytical query

PACK_MANUAL_BASELINES_USD: dict[str, float] = {
    "retail_margin_demand": 420.0,
    "saas_churn_shapley_ct": 500.0,
    "cfo_variance_iceberg": 480.0,
}


def estimate_llm_cost_usd(
    model_id: str,
    input_tokens: int,
    output_tokens: int,
) -> float:
    """Compute exact USD token cost from MODEL_CATALOG published rates."""
    spec = MODEL_CATALOG.get(model_id)
    if spec is None:
        raise ValueError(f"Unknown model_id for pricing: {model_id!r}")
    in_cost = (max(0, input_tokens) / 1_000_000.0) * spec.input_cost_per_1m_usd
    out_cost = (max(0, output_tokens) / 1_000_000.0) * spec.output_cost_per_1m_usd
    return round(in_cost + out_cost, 6)


def estimate_bq_scan_cost_usd(bytes_billed: int) -> float:
    """Compute BigQuery on-demand scan cost at $6.25 / TiB."""
    if bytes_billed <= 0:
        return 0.0
    return round((bytes_billed / BYTES_PER_TIB) * BQ_USD_PER_TIB, 6)


def estimate_monthly_tco(
    *,
    pack_id: str,
    monthly_queries: int,
    synthesis_model: str = DEFAULT_SYNTHESIS_MODEL,
    manual_baseline_usd: float | None = None,
    enable_tier2_governance: bool = True,
) -> dict[str, TierTCOEstimate]:
    """Model Tier-1 Serverless vs. Tier-2 Enterprise Monthly GCP TCO & ROI."""
    if synthesis_model not in MODEL_CATALOG:
        raise ValueError(f"Unknown synthesis_model: {synthesis_model!r}")
    queries = max(50, min(monthly_queries, 250_000))
    baseline_per_q = (
        manual_baseline_usd
        if manual_baseline_usd is not None and manual_baseline_usd > 0
        else PACK_MANUAL_BASELINES_USD.get(pack_id, 420.0)
    )

    per_query_ai = estimate_llm_cost_usd(
        synthesis_model, AVG_INPUT_TOKENS_PER_QUERY, AVG_OUTPUT_TOKENS_PER_QUERY
    )
    monthly_ai_usd = round(per_query_ai * queries, 2)

    # BigQuery SQL + BigLake Parquet storage + weekly BQML CT retrain
    scan_bytes_month = queries * AVG_SCAN_BYTES_PER_QUERY
    billable_bytes = max(0, scan_bytes_month - BYTES_PER_TIB)  # 1 TiB/mo free tier
    t1_bq_ml = round(estimate_bq_scan_cost_usd(billable_bytes) + 2.50, 2)
    t1_hosting_ct = round(1.80 + (queries / 1000.0) * 1.15, 2)
    t1_total = round(monthly_ai_usd + t1_bq_ml + t1_hosting_ct, 2)

    # Tier 2 adds warm Cloud Run (min-instances=1), Cloud IAP, Dataplex Universal Catalog & Vertex Pipelines/Monitoring
    t2_bq_ml = round(t1_bq_ml + 48.00 + (queries / 1000.0) * 1.40, 2)
    t2_governance_addon = 265.00 if enable_tier2_governance else 0.0
    t2_hosting_ct = round(74.00 + t2_governance_addon + (queries / 1000.0) * 1.85, 2)
    t2_total = round(monthly_ai_usd + t2_bq_ml + t2_hosting_ct, 2)

    manual_monthly = round(queries * baseline_per_q, 2)

    def _build_tier(name: str, bq_ml: float, hosting: float, total: float) -> TierTCOEstimate:
        annual_savings = round(max(0.0, (manual_monthly - total) * 12.0), 2)
        roi = round((manual_monthly - total) / total, 1) if total > 0 else 0.0
        return TierTCOEstimate(
            tier_name=name,
            ai_reasoning_usd=monthly_ai_usd,
            lakehouse_bq_ml_usd=bq_ml,
            hosting_and_ct_governance_usd=hosting,
            total_monthly_usd=total,
            cost_per_query_usd=round(total / queries, 4),
            manual_monthly_baseline_usd=manual_monthly,
            annual_savings_usd=annual_savings,
            roi_multiple=max(0.0, roi),
        )

    return {
        "tier1_serverless": _build_tier(
            "Tier 1 · Serverless Lakehouse (BigQuery + BigLake + BQML + Cloud Run)",
            t1_bq_ml,
            t1_hosting_ct,
            t1_total,
        ),
        "tier2_enterprise": _build_tier(
            "Tier 2 · Enterprise Lakehouse (Warm Run + IAP + Dataplex + Vertex Pipelines)",
            t2_bq_ml,
            t2_hosting_ct,
            t2_total,
        ),
    }
