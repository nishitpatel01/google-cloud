"""Unit tests for ACC-02 attribution, Gemini 4 + Claude Opus 5.5 config, and TCO pricing."""

from __future__ import annotations

import pytest

from app.core.attribution import (
    DEFAULT_BQ_DATASET,
    DEFAULT_FIRESTORE_DATABASE,
    SOLUTION_ID,
    build_gcp_labels,
    default_gcs_bucket_name,
    validate_gcp_labels,
)
from app.core.config import (
    DEFAULT_SYNTHESIS_MODEL,
    MODEL_CATALOG,
    Settings,
    validate_model_pair,
)
from app.core.pricing import (
    estimate_bq_scan_cost_usd,
    estimate_llm_cost_usd,
    estimate_monthly_tco,
)


def test_mandatory_6_key_gcp_labels_and_acc02_naming() -> None:
    labels = build_gcp_labels(tier="tier1_serverless", managed_by="deploy_script", env="demo", component="bqml")
    assert validate_gcp_labels(labels) == []
    assert labels["solution_id"] == SOLUTION_ID == "acc02"
    assert labels["solution"] == "lakehouse_mlops"
    assert labels["component"] == "bqml"
    assert DEFAULT_BQ_DATASET.startswith("acc02_")
    assert DEFAULT_FIRESTORE_DATABASE.startswith("acc02-")
    assert default_gcs_bucket_name("Example-Proj-01") == "example-proj-01-acc02-lakehouse-mlops"


def test_gemini4_family_and_claude_opus_catalog_present() -> None:
    assert DEFAULT_SYNTHESIS_MODEL == "gemini-4-hydrogen"
    for model_id in (
        "gemini-4-hydrogen",
        "gemini-4-neon",
        "gemini-4-argon",
        "gemini-4-carbon",
        "claude-opus-5-5",
        "vertex-genai-eval",
        "gemini-2.5-flash",
        "gemini-2.5-pro",
    ):
        assert model_id in MODEL_CATALOG

    assert MODEL_CATALOG["gemini-4-hydrogen"].location == "global"
    assert MODEL_CATALOG["gemini-4-hydrogen"].input_cost_per_1m_usd == 1.50
    assert MODEL_CATALOG["gemini-4-hydrogen"].output_cost_per_1m_usd == 7.50
    assert MODEL_CATALOG["claude-opus-5-5"].input_cost_per_1m_usd == 5.00
    assert MODEL_CATALOG["claude-opus-5-5"].output_cost_per_1m_usd == 25.00


def test_validate_model_pair_enforces_judge_not_equal_synthesis() -> None:
    assert validate_model_pair("gemini-4-hydrogen", "vertex-genai-eval") == (
        "gemini-4-hydrogen",
        "vertex-genai-eval",
    )
    assert validate_model_pair("gemini-4-hydrogen", "claude-opus-5-5") == (
        "gemini-4-hydrogen",
        "claude-opus-5-5",
    )
    assert validate_model_pair("gemini-4-carbon", None) == ("gemini-4-carbon", None)

    with pytest.raises(ValueError, match="judge_model != synthesis_model"):
        validate_model_pair("gemini-4-hydrogen", "gemini-4-hydrogen")

    with pytest.raises(ValueError, match="Unsupported synthesis model"):
        validate_model_pair("claude-opus-5-5", "vertex-genai-eval")


def test_settings_rejects_wildcard_cors() -> None:
    s = Settings(allowed_origins="https://app.example.com,http://localhost:5173")
    assert len(s.cors_origins) == 2

    bad = Settings(allowed_origins="*")
    with pytest.raises(ValueError, match="Wildcard CORS"):
        _ = bad.cors_origins


def test_tco_modeler_supports_gemini4_and_claude_opus_5_5() -> None:
    g4 = estimate_monthly_tco(
        pack_id="retail_margin_demand",
        monthly_queries=1000,
        synthesis_model="gemini-4-hydrogen",
    )
    opus = estimate_monthly_tco(
        pack_id="retail_margin_demand",
        monthly_queries=1000,
        synthesis_model="claude-opus-5-5",
    )
    assert g4["tier1_serverless"].ai_reasoning_usd > 0
    assert opus["tier1_serverless"].ai_reasoning_usd > g4["tier1_serverless"].ai_reasoning_usd
    assert g4["tier2_enterprise"].total_monthly_usd > g4["tier1_serverless"].total_monthly_usd
    assert g4["tier1_serverless"].roi_multiple > 100.0
    assert estimate_llm_cost_usd("gemini-4-hydrogen", 1_000_000, 1_000_000) == 9.0
    assert estimate_bq_scan_cost_usd(0) == 0.0
    assert estimate_bq_scan_cost_usd(1024**4) == 6.25
