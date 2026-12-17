"""Token, Cloud Vision API v1 & Monthly Scrap/OOS/Labor ROI + 5-Model TCO Modeler for STR-10."""

from __future__ import annotations

from app.core.config import MODEL_CATALOG
from app.core.models import TCOEstimateRequest, TCOEstimateResponse

# Cloud Vision API list pricing: ~$1.50 per 1,000 units per feature (TEXT_DETECTION, LABEL_DETECTION, OBJECT_LOCALIZATION)
VISION_COST_PER_1K_FEATURES_USD = 1.50
AVG_INPUT_TOKENS_PER_IMAGE = 2_400  # image + taxonomy + OCR + 4 eCFR clauses
AVG_OUTPUT_TOKENS_PER_IMAGE = 380


def estimate_llm_cost_usd(model_id: str, *, input_tokens: int, output_tokens: int) -> float:
    spec = MODEL_CATALOG.get(model_id)
    if spec is None:
        return 0.0
    cost = (max(0, input_tokens) / 1_000_000.0) * spec.input_cost_per_1m_usd + (
        max(0, output_tokens) / 1_000_000.0
    ) * spec.output_cost_per_1m_usd
    return round(cost, 6)


def estimate_vision_api_cost_usd(*, feature_count: int = 3, images: int = 1) -> float:
    if feature_count <= 0 or images <= 0:
        return 0.0
    return round((feature_count * images / 1_000.0) * VISION_COST_PER_1K_FEATURES_USD, 6)


def calculate_monthly_tco_and_roi(req: TCOEstimateRequest) -> TCOEstimateResponse:
    """Compute monthly Tier-1 Serverless vs. Tier-2 Dataflow TCO and Scrap/Labor ROI."""
    billable = max(1, int(round(req.images_per_month * (1.0 - req.bad_frame_reject_pct))))
    llm_cost = estimate_llm_cost_usd(
        req.synthesis_model,
        input_tokens=billable * AVG_INPUT_TOKENS_PER_IMAGE,
        output_tokens=billable * AVG_OUTPUT_TOKENS_PER_IMAGE,
    )
    # Cloud Vision 2 core features (TEXT_DETECTION + OBJECT_LOCALIZATION) + LABEL_DETECTION = 3
    # First 1,000 units/feature/month free tier respected on pilot volumes
    billable_vision_imgs = max(0, billable - 1_000)
    vision_cost = round(estimate_vision_api_cost_usd(feature_count=3, images=billable_vision_imgs), 2)

    # BigQuery batch load is $0; storage + Firestore + GCS + Pub/Sub
    bq_fs_gcs = round(1.50 + (req.images_per_month / 10_000.0) * 1.40, 2)
    cloud_run = round((req.images_per_month / 10_000.0) * 4.50, 2)

    tier1_total = round(llm_cost + vision_cost + bq_fs_gcs + cloud_run, 2)
    cost_per_img = round(tier1_total / req.images_per_month, 5)

    # Tier-2 Dataflow Flex workers + warm min-instances=1 + ALB/IAP + 7-yr archive
    tier2_overhead = round(95.0 + (billable / 25_000.0) * 38.0, 2) if req.include_tier2_dataflow else 0.0
    tier2_total = round(tier1_total + tier2_overhead, 2)

    # Assume AI automates 75% of routine visual review time (human focuses on exceptions/CAPA)
    manual_hours_mo = (req.images_per_month * req.manual_seconds_per_image) / 3600.0
    labor_savings = round(manual_hours_mo * 0.75 * req.inspector_hourly_rate_usd, 2)
    scrap_avoided = round(
        (req.escaped_batches_per_year / 12.0) * req.avg_scrap_cost_per_batch_usd * req.detection_catch_rate_pct,
        2,
    )
    total_savings = round(labor_savings + scrap_avoided, 2)
    annual_net = round((total_savings - tier1_total) * 12.0, 2)
    roi_mult = round(total_savings / max(1.0, tier1_total), 1)

    return TCOEstimateResponse(
        synthesis_model=req.synthesis_model,
        images_per_month=req.images_per_month,
        billable_images_per_month=billable,
        llm_monthly_usd=round(llm_cost, 2),
        vision_api_monthly_usd=vision_cost,
        bq_fs_gcs_monthly_usd=bq_fs_gcs,
        cloud_run_monthly_usd=cloud_run,
        tier1_total_monthly_usd=tier1_total,
        tier1_cost_per_image_usd=cost_per_img,
        tier2_dataflow_overhead_usd=tier2_overhead,
        tier2_total_monthly_usd=tier2_total,
        monthly_labor_savings_usd=labor_savings,
        monthly_scrap_avoided_usd=scrap_avoided,
        monthly_total_savings_usd=total_savings,
        annual_net_savings_usd=annual_net,
        direct_roi_multiple=roi_mult,
    )
