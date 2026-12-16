"""Runtime configuration, strictly Gemini 4 + Claude Opus 5.5 catalog, and judge!=synthesis guard."""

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
    provider: Literal["vertex_gemini", "vertex_eval", "vertex_anthropic"]
    location: str
    input_cost_per_1m_usd: float
    output_cost_per_1m_usd: float
    supports_synthesis: bool = True
    supports_judge: bool = True
    supports_maps_grounding: bool = False
    notes: str = ""


# Strictly Gemini 4 LLM family + Claude Opus 5.5 (no legacy LLM generations).
DEFAULT_SYNTHESIS_MODEL = "gemini-4-hydrogen"
DEFAULT_EVAL_AUTORATER_MODEL = "gemini-4-neon"
ALTERNATE_EVAL_AUTORATER_MODEL = "gemini-4-argon"
DEFAULT_EMBEDDING_MODEL = "gemini-embedding-2"
EMBEDDING_DIMENSION = 3072

MODEL_CATALOG: dict[str, ModelSpec] = {
    "gemini-4-hydrogen": ModelSpec(
        model_id="gemini-4-hydrogen",
        display_name="Gemini 4 Hydrogen (Default · Dispatch & Maps Grounding)",
        provider="vertex_gemini",
        location="global",
        input_cost_per_1m_usd=1.50,
        output_cost_per_1m_usd=7.50,
        supports_synthesis=True,
        supports_judge=True,
        supports_maps_grounding=True,
        notes="Default Gemini 4 model for dispatch intent parsing, Vertex AI Google Maps grounding, and grounded rationale",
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
        supports_maps_grounding=True,
        notes="Frontier-fast Gemini 4 reasoning for complex multi-constraint dispatch trade-offs and Vertex Eval autorating",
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
        supports_maps_grounding=True,
        notes="Efficient Gemini 4 reasoning for FMCSA/CMS/FDA multi-clause compliance audits and alternate autorating",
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
        supports_maps_grounding=True,
        notes="Strongest Gemini 4 reasoning model for complex regional re-planning and escalation analysis",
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
        supports_maps_grounding=False,
        notes="Cross-family Vertex Model Garden independent judge and enterprise TCO benchmark model",
    ),
    "vertex-genai-eval": ModelSpec(
        model_id="vertex-genai-eval",
        display_name="Vertex AI GenAI Evaluation (Global · Gemini 4 Autorater)",
        provider="vertex_eval",
        location="global",
        input_cost_per_1m_usd=3.00,
        output_cost_per_1m_usd=15.00,
        supports_synthesis=False,
        supports_judge=True,
        supports_maps_grounding=False,
        notes="Managed Vertex AI :evaluateInstances (locations/global) backed by Gemini 4 Neon/Argon autorater",
    ),
}

TCO_MODEL_IDS: tuple[str, ...] = (
    "gemini-4-hydrogen",
    "gemini-4-neon",
    "gemini-4-argon",
    "gemini-4-carbon",
    "claude-opus-5-5",
)


def resolve_eval_autorater(synthesis_model: str) -> str:
    """Select an independent Gemini 4 autorater for Vertex AI :evaluateInstances on global."""
    if synthesis_model == DEFAULT_EVAL_AUTORATER_MODEL:
        return ALTERNATE_EVAL_AUTORATER_MODEL
    return DEFAULT_EVAL_AUTORATER_MODEL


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

    app_version: str = "0.3.0"
    demo_mode: Literal["replay", "live"] = "replay"
    gcp_project_id: str = ""
    gcp_region: str = "us-central1"
    bq_location: str = "US"
    bq_dataset: str = DEFAULT_BQ_DATASET
    firestore_database: str = DEFAULT_FIRESTORE_DATABASE
    gcs_bucket: str = ""

    # Optional server-side Google Maps Platform API key (ADC + X-Goog-User-Project is used by default)
    maps_api_key: str = ""
    maps_api_key_secret_name: str = ""
    enable_route_optimization_tier2: bool = False

    model_armor_template_id: str = ""
    model_armor_location: str = "us-central1"
    dispatch_webhook_url: str = ""

    # Deterministic Solver & Resource Bounds
    enforce_zero_constraint_violation: bool = True
    max_upload_bytes: int = Field(default=10 * 1024 * 1024, ge=1024, le=25 * 1024 * 1024)
    max_matrix_elements: int = Field(default=100, ge=4, le=625)
    max_two_opt_iterations: int = Field(default=50, ge=0, le=200)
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
        return "your-gcp-project-str07-maps-fleet-optimizer"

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

    def gcp_labels(
        self,
        *,
        component: str | None = None,
        extra: dict[str, str] | None = None,
    ) -> dict[str, str]:
        return build_gcp_labels(
            tier=self.gcp_tier,
            managed_by=self.gcp_managed_by,
            env=self.gcp_env,
            component=component,
            extra=extra,
        )
