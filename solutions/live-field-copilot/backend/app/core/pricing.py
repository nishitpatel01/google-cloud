"""Per-inspection cost accounting & Monthly GCP Tier-1 / Tier-2 Truck-Roll ROI modeler."""

from __future__ import annotations

from app.core.config import DEFAULT_LIVE_MODEL, DEFAULT_SYNTHESIS_MODEL, MODEL_CATALOG
from app.core.models import TCOEstimateRequest, TCOEstimateResponse


def estimate_llm_cost_usd(model_id: str, *, input_tokens: int, output_tokens: int) -> float:
    spec = MODEL_CATALOG.get(model_id, MODEL_CATALOG[DEFAULT_SYNTHESIS_MODEL])
    cost = (
        (max(0, input_tokens) / 1_000_000.0) * spec.input_cost_per_1m_usd
        + (max(0, output_tokens) / 1_000_000.0) * spec.output_cost_per_1m_usd
    )
    return round(cost, 6)


def estimate_live_session_cost_usd(active_minutes: float, *, live_model: str = DEFAULT_LIVE_MODEL) -> float:
    spec = MODEL_CATALOG.get(live_model, MODEL_CATALOG[DEFAULT_LIVE_MODEL])
    return round(max(0.0, active_minutes) * spec.live_audio_video_cost_per_min_usd, 6)


def calculate_monthly_tco_and_roi(req: TCOEstimateRequest) -> TCOEstimateResponse:
    """Compute Monthly Tier-1 Serverless vs. Tier-2 Enterprise TCO and repeat truck-roll avoidance ROI."""
    synth_spec = MODEL_CATALOG.get(req.synthesis_model, MODEL_CATALOG[DEFAULT_SYNTHESIS_MODEL])
    live_spec = MODEL_CATALOG[DEFAULT_LIVE_MODEL]

    monthly_live_minutes = round(req.monthly_jobs * req.avg_live_minutes_per_job, 1)

    # 1. Gemini Live API bidirectional audio + 1 FPS JPEG camera (~$0.06/active min)
    live_stream_usd = monthly_live_minutes * live_spec.live_audio_video_cost_per_min_usd

    # 2. ADK SafetyMonitorAgent + RepairGuidanceAgent (~4 frame taps/job, 4,500 in / 750 out tokens per job)
    safety_adk_usd = req.monthly_jobs * (
        (4500.0 / 1_000_000.0) * synth_spec.input_cost_per_1m_usd
        + (750.0 / 1_000_000.0) * synth_spec.output_cost_per_1m_usd
    )

    # 3. Cloud Run WebSocket relay (scale-to-zero Tier 1 vs warm min-instances=1 Tier 2)
    cloud_run_t1_usd = max(2.0, monthly_live_minutes * 0.0032)
    cloud_run_t2_usd = 72.0 + monthly_live_minutes * 0.0038

    # 4. BigQuery Hybrid RRF + Firestore EHS ledger + GCS snapshots + Model Armor
    data_plane_t1_usd = 2.0 + req.monthly_jobs * 0.0045
    data_plane_t2_usd = 145.0 + req.monthly_jobs * 0.012  # + Vertex RAG Engine + video archive
    tier2_security_addon_usd = 260.0 if req.include_tier2_enterprise else 0.0  # ALB + Cloud IAP + Model Armor high-vol

    tier1_total = round(live_stream_usd + safety_adk_usd + cloud_run_t1_usd + data_plane_t1_usd, 2)
    tier2_total = round(
        live_stream_usd + safety_adk_usd + cloud_run_t2_usd + data_plane_t2_usd + tier2_security_addon_usd,
        2,
    )

    cost_per_job_t1 = round(tier1_total / max(1, req.monthly_jobs), 4)
    cost_per_job_t2 = round(tier2_total / max(1, req.monthly_jobs), 4)

    avoided_rolls = round(req.monthly_jobs * req.repeat_dispatch_avoidance_rate, 1)
    monthly_savings = round(avoided_rolls * req.truck_roll_cost_usd, 2)
    annual_net = round((monthly_savings - tier1_total) * 12.0, 2)
    direct_roi = round(monthly_savings / max(1.0, tier1_total), 1)

    return TCOEstimateResponse(
        synthesis_model=synth_spec.model_id,
        live_model=live_spec.model_id,
        monthly_jobs=req.monthly_jobs,
        monthly_live_minutes=monthly_live_minutes,
        tier1_monthly_gcp_usd=tier1_total,
        tier2_monthly_gcp_usd=tier2_total,
        cost_per_job_tier1_usd=cost_per_job_t1,
        cost_per_job_tier2_usd=cost_per_job_t2,
        avoided_truck_rolls_per_month=avoided_rolls,
        monthly_truck_roll_savings_usd=monthly_savings,
        annual_net_savings_usd=annual_net,
        direct_roi_multiple=direct_roi,
        breakdown={
            "gemini_live_audio_video_usd": round(live_stream_usd, 2),
            "adk_safety_guardian_usd": round(safety_adk_usd, 2),
            "cloud_run_ws_t1_usd": round(cloud_run_t1_usd, 2),
            "data_plane_t1_usd": round(data_plane_t1_usd, 2),
            "tier2_enterprise_delta_usd": round(max(0.0, tier2_total - tier1_total), 2),
        },
    )
