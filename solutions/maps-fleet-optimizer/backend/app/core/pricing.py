"""Per-optimization cost accounting & Monthly GCP Tier-1/Tier-2 Fleet Mileage & Overtime ROI modeler."""

from __future__ import annotations

from app.core.config import DEFAULT_SYNTHESIS_MODEL, MODEL_CATALOG
from app.core.models import TCOEstimateRequest, TCOEstimateResponse

# Indicative Google Maps Platform SKU rates (USD per 1,000 requests/elements, Essentials/Pro field-masked)
PLACES_SEARCH_PRO_PER_1K_USD = 32.0
ROUTES_MATRIX_PRO_PER_1K_ELEMENTS_USD = 10.0
VERTEX_MAPS_GROUNDING_PER_1K_USD = 25.0
# EPA light-duty commercial van average emissions factor (~0.404 kg CO2 / mile)
KG_CO2_PER_MILE = 0.404


def estimate_llm_cost_usd(model_id: str, *, input_tokens: int, output_tokens: int) -> float:
    spec = MODEL_CATALOG.get(model_id, MODEL_CATALOG[DEFAULT_SYNTHESIS_MODEL])
    cost = (
        (max(0, input_tokens) / 1_000_000.0) * spec.input_cost_per_1m_usd
        + (max(0, output_tokens) / 1_000_000.0) * spec.output_cost_per_1m_usd
    )
    return round(cost, 6)


def estimate_maps_call_cost_usd(
    *,
    places_calls: int = 0,
    matrix_elements: int = 0,
    maps_grounding_calls: int = 0,
) -> float:
    cost = (
        (max(0, places_calls) / 1000.0) * PLACES_SEARCH_PRO_PER_1K_USD
        + (max(0, matrix_elements) / 1000.0) * ROUTES_MATRIX_PRO_PER_1K_ELEMENTS_USD
        + (max(0, maps_grounding_calls) / 1000.0) * VERTEX_MAPS_GROUNDING_PER_1K_USD
    )
    return round(cost, 6)


def calculate_monthly_tco_and_roi(req: TCOEstimateRequest) -> TCOEstimateResponse:
    """Compute Monthly Tier-1 Serverless vs. Tier-2 Enterprise TCO and Fleet Mileage/Overtime ROI."""
    synth_spec = MODEL_CATALOG.get(req.synthesis_model, MODEL_CATALOG[DEFAULT_SYNTHESIS_MODEL])

    # Assume 1 morning dispatch optimization + ~1.5 intraday re-plans per operating day per ~10 vehicles
    clusters = max(1, (req.fleet_size + 9) // 10)
    monthly_optimizations = int(round(clusters * req.operating_days_per_month * 2.5))

    # 1. Gemini 4 ADK Dispatch Coordinator (~5,500 input / 900 output tokens per optimization)
    llm_usd = monthly_optimizations * (
        (5500.0 / 1_000_000.0) * synth_spec.input_cost_per_1m_usd
        + (900.0 / 1_000_000.0) * synth_spec.output_cost_per_1m_usd
    )

    # 2. Field-masked Google Maps Platform calls (cached depot/clinic places + 1 matrix batch + 1 grounding call)
    avg_matrix_elements = min(100, (req.avg_stops_per_vehicle_day + 2) ** 2)
    maps_usd = monthly_optimizations * estimate_maps_call_cost_usd(
        places_calls=1,
        matrix_elements=avg_matrix_elements,
        maps_grounding_calls=1,
    )

    # 3. Cloud Run FastAPI + BigQuery Hybrid RRF + Firestore + GCS + Model Armor ($0 idle)
    cloud_run_t1_usd = max(2.0, monthly_optimizations * 0.004)
    data_plane_t1_usd = 2.0 + monthly_optimizations * 0.005

    # Tier-2 Enterprise: warm Cloud Run, Google Cloud Route Optimization API, Global ALB + Cloud IAP
    cloud_run_t2_usd = 68.0 + monthly_optimizations * 0.005
    route_opt_t2_usd = 40.0 + (req.fleet_size * req.operating_days_per_month * req.avg_stops_per_vehicle_day * 0.003)
    tier2_security_addon_usd = 220.0 if req.include_tier2_enterprise else 0.0

    tier1_total = round(llm_usd + maps_usd + cloud_run_t1_usd + data_plane_t1_usd, 2)
    tier2_total = round(
        llm_usd + maps_usd + cloud_run_t2_usd + data_plane_t1_usd + route_opt_t2_usd + tier2_security_addon_usd,
        2,
    )

    cost_per_opt_t1 = round(tier1_total / max(1, monthly_optimizations), 4)
    cost_per_opt_t2 = round(tier2_total / max(1, monthly_optimizations), 4)

    # Direct fleet ROI: mileage reduction + avoided overtime (1.5x OT labor rate)
    monthly_baseline_miles = round(req.fleet_size * req.operating_days_per_month * req.avg_miles_per_vehicle_day, 1)
    monthly_miles_saved = round(monthly_baseline_miles * req.mileage_reduction_pct, 1)
    monthly_mileage_savings = round(monthly_miles_saved * req.cost_per_mile_usd, 2)

    monthly_ot_hours_saved = round(
        (req.fleet_size * req.operating_days_per_month * req.overtime_min_saved_per_vehicle_day) / 60.0,
        1,
    )
    monthly_ot_savings = round(monthly_ot_hours_saved * req.hourly_labor_rate_usd * 1.5, 2)

    monthly_total_savings = round(monthly_mileage_savings + monthly_ot_savings, 2)
    annual_net = round((monthly_total_savings - tier1_total) * 12.0, 2)
    direct_roi = round(monthly_total_savings / max(1.0, tier1_total), 1)
    co2_saved_kg = round(monthly_miles_saved * KG_CO2_PER_MILE, 1)

    return TCOEstimateResponse(
        synthesis_model=synth_spec.model_id,
        fleet_size=req.fleet_size,
        monthly_optimizations=monthly_optimizations,
        monthly_baseline_miles=monthly_baseline_miles,
        monthly_miles_saved=monthly_miles_saved,
        monthly_overtime_hours_saved=monthly_ot_hours_saved,
        tier1_monthly_gcp_usd=tier1_total,
        tier2_monthly_gcp_usd=tier2_total,
        cost_per_optimization_tier1_usd=cost_per_opt_t1,
        cost_per_optimization_tier2_usd=cost_per_opt_t2,
        monthly_mileage_savings_usd=monthly_mileage_savings,
        monthly_overtime_savings_usd=monthly_ot_savings,
        monthly_total_savings_usd=monthly_total_savings,
        annual_net_savings_usd=annual_net,
        direct_roi_multiple=direct_roi,
        estimated_co2_kg_saved_per_month=co2_saved_kg,
        breakdown={
            "gemini4_adk_usd": round(llm_usd, 2),
            "google_maps_platform_usd": round(maps_usd, 2),
            "cloud_run_t1_usd": round(cloud_run_t1_usd, 2),
            "data_plane_t1_usd": round(data_plane_t1_usd, 2),
            "tier2_enterprise_delta_usd": round(max(0.0, tier2_total - tier1_total), 2),
        },
    )
