"""Runtime configuration, Vertex AI Gemini Live + Gemini 4 + Claude Opus 5.5 catalog, and judge!=synthesis guard."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.attribution import (
    DEFAULT_BQ_DATASET,
    DEFAULT_FIRESTORE_DATABASE,
    build_gcp_labels,
    default_gcs_bucket_name,
)


@dataclass(frozen=True)
class ModelSpec:
    model_id: str
    display_name: str
    provider: Literal["vertex_live", "vertex_gemini", "vertex_eval", "vertex_anthropic"]
    location: str
    input_cost_per_1m_usd: float
    output_cost_per_1m_usd: float
    live_audio_video_cost_per_min_usd: float = 0.0
    supports_live: bool = False
    supports_synthesis: bool = True
    supports_judge: bool = True
    supports_vision: bool = True
    notes: str = ""


DEFAULT_LIVE_MODEL = "gemini-live-2.5-flash-native-audio"
DEFAULT_SYNTHESIS_MODEL = "gemini-4-hydrogen"
DEFAULT_EMBEDDING_MODEL = "gemini-embedding-2"
EMBEDDING_DIMENSION = 3072

MODEL_CATALOG: dict[str, ModelSpec] = {
    "gemini-live-2.5-flash-native-audio": ModelSpec(
        model_id="gemini-live-2.5-flash-native-audio",
        display_name="Gemini Live 2.5 Flash Native Audio (Bidirectional Voice + 1 FPS Camera)",
        provider="vertex_live",
        location="us-central1",
        input_cost_per_1m_usd=0.50,
        output_cost_per_1m_usd=2.00,
        live_audio_video_cost_per_min_usd=0.06,
        supports_live=True,
        supports_synthesis=False,
        supports_judge=False,
        supports_vision=True,
        notes="Vertex AI WebSocket Live API: 16kHz PCM mic + 1 FPS JPEG camera -> 24kHz native voice + VAD barge-in + tools",
    ),
    "gemini-4-hydrogen": ModelSpec(
        model_id="gemini-4-hydrogen",
        display_name="Gemini 4 Hydrogen (Default · Safety Guardian & Vision Agent)",
        provider="vertex_gemini",
        location="global",
        input_cost_per_1m_usd=1.50,
        output_cost_per_1m_usd=7.50,
        supports_synthesis=True,
        supports_judge=True,
        supports_vision=True,
        notes="Default Gemini 4 multimodal frame-tap SafetyMonitorAgent & OSHA/EPA SOP grounding (1M context)",
    ),
    "gemini-4-neon": ModelSpec(
        model_id="gemini-4-neon",
        display_name="Gemini 4 Neon (Frontier Fast)",
        provider="vertex_gemini",
        location="global",
        input_cost_per_1m_usd=3.00,
        output_cost_per_1m_usd=15.00,
        supports_synthesis=True,
        supports_judge=True,
        supports_vision=True,
        notes="Frontier-level electrical schematic, gauge reading, and multi-hazard visual reasoning",
    ),
    "gemini-4-argon": ModelSpec(
        model_id="gemini-4-argon",
        display_name="Gemini 4 Argon (Efficient Reasoning)",
        provider="vertex_gemini",
        location="global",
        input_cost_per_1m_usd=4.00,
        output_cost_per_1m_usd=20.00,
        supports_synthesis=True,
        supports_judge=True,
        supports_vision=True,
        notes="Efficient Gemini 4 reasoning for OSHA/EPA multi-clause compliance audits",
    ),
    "gemini-4-carbon": ModelSpec(
        model_id="gemini-4-carbon",
        display_name="Gemini 4 Carbon (Strongest Reasoning)",
        provider="vertex_gemini",
        location="global",
        input_cost_per_1m_usd=4.00,
        output_cost_per_1m_usd=20.00,
        supports_synthesis=True,
        supports_judge=True,
        supports_vision=True,
        notes="Strongest Gemini 4 reasoning model for complex high-voltage & industrial root-cause diagnostics",
    ),
    "claude-opus-5-5": ModelSpec(
        model_id="claude-opus-5-5",
        display_name="Anthropic Claude Opus 5.5 (Vertex Model Garden)",
        provider="vertex_anthropic",
        location="global",
        input_cost_per_1m_usd=5.00,
        output_cost_per_1m_usd=25.00,
        supports_synthesis=False,
        supports_judge=True,
        supports_vision=False,
        notes="Cross-family Vertex Model Garden independent judge & enterprise TCO benchmark model",
    ),
    "vertex-genai-eval": ModelSpec(
        model_id="vertex-genai-eval",
        display_name="Vertex AI GenAI Evaluation (GA)",
        provider="vertex_eval",
        location="us-central1",
        input_cost_per_1m_usd=1.25,
        output_cost_per_1m_usd=10.00,
        supports_synthesis=False,
        supports_judge=True,
        supports_vision=False,
        notes="Managed Google Cloud Vertex AI GenAI Evaluation :evaluateInstances autorater",
    ),
    "gemini-2.5-flash": ModelSpec(
        model_id="gemini-2.5-flash",
        display_name="Gemini 2.5 Flash (Cost-Optimized Regional)",
        provider="vertex_gemini",
        location="us-central1",
        input_cost_per_1m_usd=0.30,
        output_cost_per_1m_usd=2.50,
        supports_synthesis=True,
        supports_judge=True,
        supports_vision=True,
        notes="Ultra-low-cost regional fallback for high-volume field inspections",
    ),
    "gemini-2.5-pro": ModelSpec(
        model_id="gemini-2.5-pro",
        display_name="Gemini 2.5 Pro (Legacy Reasoning)",
        provider="vertex_gemini",
        location="us-central1",
        input_cost_per_1m_usd=1.25,
        output_cost_per_1m_usd=10.00,
        supports_synthesis=True,
        supports_judge=True,
        supports_vision=True,
        notes="Legacy regional reasoning model",
    ),
}

TCO_MODEL_IDS: tuple[str, ...] = (
    "gemini-4-hydrogen",
    "gemini-4-neon",
    "gemini-4-argon",
    "gemini-4-carbon",
    "claude-opus-5-5",
    "gemini-2.5-flash",
    "gemini-2.5-pro",
)


def validate_model_pair(synthesis_model: str, judge_model: str | None) -> tuple[str, str | None]:
    """Validate synthesis and optional judge models and enforce judge_model != synthesis_model."""
    if synthesis_model not in MODEL_CATALOG or not MODEL_CATALOG[synthesis_model].supports_synthesis:
        raise ValueError(f"Unsupported synthesis model: {synthesis_model!r}")
    if judge_model is None or judge_model == "":
        return synthesis_model, None
    if judge_model not in MODEL_CATALOG or not MODEL_CATALOG[judge_model].supports_judge:
        raise ValueError(f"Unsupported judge model: {judge_model!r}")
    if judge_model == synthesis_model:
        raise ValueError(
            f"Independent evaluation requires judge_model != synthesis_model (both set to {synthesis_model!r})"
        )
    return synthesis_model, judge_model


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_version: str = "0.6.0"
    demo_mode: Literal["replay", "live"] = "replay"
    gcp_project_id: str = ""
    gcp_region: str = "us-central1"
    bq_location: str = "US"
    bq_dataset: str = DEFAULT_BQ_DATASET
    firestore_database: str = DEFAULT_FIRESTORE_DATABASE
    gcs_bucket: str = ""
    live_api_model: str = DEFAULT_LIVE_MODEL
    live_api_location: str = "us-central1"
    model_armor_template_id: str = ""
    model_armor_location: str = "us-central1"
    cmms_webhook_url: str = ""

    # Deterministic Field Safety & WebSocket Backpressure Limits
    default_safety_confidence_threshold: float = Field(default=0.82, ge=0.50, le=0.99)
    enforce_zero_unsafe_override: bool = True
    max_upload_bytes: int = Field(default=10 * 1024 * 1024, ge=1024, le=25 * 1024 * 1024)
    max_frame_bytes: int = Field(default=200 * 1024, ge=4096, le=2 * 1024 * 1024)
    ws_max_queue_size: int = Field(default=8, ge=2, le=32)
    ws_session_timeout_s: int = Field(default=3600, ge=60, le=3600)
    max_bytes_billed: int = Field(
        default=100 * 1024 * 1024,
        ge=1024 * 1024,
        le=10 * 1024 * 1024 * 1024,
    )

    gcp_env: str = "dev"
    gcp_tier: Literal["tier1_serverless", "tier2_enterprise"] = "tier1_serverless"
    gcp_managed_by: str = "app_runtime"

    require_iap_auth: bool = False
    iap_expected_audience: str = ""
    allowed_origins: str = (
        "http://127.0.0.1:5173,http://localhost:5173,"
        "http://127.0.0.1:8000,http://localhost:8000"
    )
    rate_limit_per_min: int = Field(default=60, ge=5, le=1000)

    solution_root: Path = Field(
        default_factory=lambda: Path(__file__).resolve().parents[3]
    )

    @field_validator("demo_mode", mode="before")
    @classmethod
    def _normalize_mode(cls, v: str) -> str:
        return (v or "replay").strip().lower()

    @property
    def live_capable(self) -> bool:
        return bool(self.gcp_project_id.strip())

    @property
    def model_armor_configured(self) -> bool:
        return bool(self.gcp_project_id.strip() and self.model_armor_template_id.strip())

    @property
    def resolved_gcs_bucket(self) -> str:
        if self.gcs_bucket.strip():
            return self.gcs_bucket.strip()
        if self.gcp_project_id.strip():
            return default_gcs_bucket_name(self.gcp_project_id)
        return "your-gcp-project-str06-live-field-copilot"

    @property
    def packs_dir(self) -> Path:
        return self.solution_root / "packs"

    @property
    def data_dir(self) -> Path:
        return self.solution_root / "data"

    @property
    def recordings_dir(self) -> Path:
        return self.data_dir / "recordings"

    @property
    def frontend_dist_dir(self) -> Path:
        return self.solution_root / "frontend" / "dist"

    def cors_origin_list(self) -> list[str]:
        origins = [o.strip() for o in self.allowed_origins.split(",") if o.strip()]
        if any(o == "*" for o in origins):
            raise ValueError("Wildcard CORS '*' is prohibited; enumerate explicit origins.")
        return origins

    def gcp_labels(self, *, component: str | None = None, extra: dict[str, str] | None = None) -> dict[str, str]:
        return build_gcp_labels(
            tier=self.gcp_tier,
            managed_by=self.gcp_managed_by,
            env=self.gcp_env,
            component=component,
            extra=extra,
        )
