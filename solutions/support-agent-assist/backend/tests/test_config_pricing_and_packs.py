"""Offline unit tests for ACC-03 config, Gemini 4 + Opus 5.5 TCO, DDL, and 3 real public packs."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.core.attribution import build_gcp_labels, validate_gcp_labels
from app.core.config import (
    DEFAULT_SYNTHESIS_MODEL,
    MODEL_CATALOG,
    TCO_MODEL_IDS,
    Settings,
    validate_model_pair,
)
from app.core.pricing import estimate_llm_cost_usd, estimate_monthly_tco
from app.packs.loader import PackRegistry

SOLUTION_ROOT = Path(__file__).resolve().parents[2]


def test_mandatory_6_key_gcp_labels_and_acc03_naming() -> None:
    labels = build_gcp_labels(tier="tier1_serverless", managed_by="app_runtime", env="demo", component="kb_search")
    assert validate_gcp_labels(labels) == []
    assert labels["solution_id"] == "acc03"
    assert labels["solution"] == "support_agent_assist"
    assert labels["portfolio"] == "gcp_ai_accelerators"


def test_gemini4_family_and_claude_opus_catalog_and_judge_guard() -> None:
    assert DEFAULT_SYNTHESIS_MODEL == "gemini-4-hydrogen"
    for mid in ("gemini-4-hydrogen", "gemini-4-neon", "gemini-4-argon", "gemini-4-carbon"):
        assert mid in MODEL_CATALOG
        assert MODEL_CATALOG[mid].location == "global"
        assert MODEL_CATALOG[mid].supports_vision is True
    assert "claude-opus-5-5" in MODEL_CATALOG
    assert "claude-opus-5-5" in TCO_MODEL_IDS
    assert "vertex-genai-eval" in MODEL_CATALOG

    # judge != synthesis strictly enforced
    assert validate_model_pair("gemini-4-hydrogen", "vertex-genai-eval") == (
        "gemini-4-hydrogen",
        "vertex-genai-eval",
    )
    with pytest.raises(ValueError, match="judge_model != synthesis_model"):
        validate_model_pair("gemini-4-hydrogen", "gemini-4-hydrogen")


def test_settings_rejects_wildcard_cors_and_tco_modeler_supports_all_models() -> None:
    bad = Settings(allowed_origins="https://app.example.com,*")
    with pytest.raises(ValueError, match="Wildcard CORS"):
        bad.cors_origin_list()

    assert estimate_llm_cost_usd("gemini-4-hydrogen", 10_000, 2_000) == 0.03

    for mid in ("gemini-4-hydrogen", "gemini-4-carbon", "claude-opus-5-5", "gemini-2.5-flash"):
        tco = estimate_monthly_tco(monthly_sessions=10_000, synthesis_model=mid)
        assert tco["tier1_serverless"]["total_monthly_usd"] > 0
        assert tco["tier2_enterprise"]["total_monthly_usd"] > tco["tier1_serverless"]["total_monthly_usd"]
        assert tco["tier1_serverless"]["roi_multiple"] > 10.0


def test_bigquery_schema_ddl_defines_all_core_tables() -> None:
    ddl = (SOLUTION_ROOT / "infra" / "sql" / "bigquery_schema.sql").read_text(encoding="utf-8")
    for tbl in ("kb_chunks", "support_analytics", "competency_scores", "crm_wrapup_audit"):
        assert f".{tbl}`" in ddl
    assert "embedding ARRAY<FLOAT64>" in ddl


def test_all_three_public_packs_pass_sha256_manifest_referential_and_png_checks() -> None:
    registry = PackRegistry(SOLUTION_ROOT / "packs")
    packs = registry.list_packs()
    assert len(packs) == 3
    ids = {p.pack_id for p in packs}
    assert ids == {"saas_tech_support", "telecom_device_vision", "regulated_sop_coach"}

    total_tickets = 0
    total_coach = 0
    total_pngs = 0
    for pack in packs:
        assert len(pack.kb_chunks) >= 10, f"Pack {pack.pack_id} has too few chunks: {len(pack.kb_chunks)}"
        assert len(pack.tickets) == 5
        assert len(pack.coach_scenarios) == 3
        total_tickets += len(pack.tickets)
        total_coach += len(pack.coach_scenarios)

        chunk_ids = {c.chunk_id for c in pack.kb_chunks}
        for t in pack.tickets:
            assert set(t.expected_chunk_ids).issubset(chunk_ids)
            if t.image_asset:
                png_path = registry.resolve_asset_path(pack.pack_id, t.image_asset)
                assert png_path.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
                total_pngs += 1

        for cs in pack.coach_scenarios:
            assert set(cs.required_clause_ids).issubset(chunk_ids)

    assert total_tickets == 15
    assert total_coach == 9
    assert total_pngs == 6

    # Path traversal blocked by asset resolver
    with pytest.raises(ValueError, match="Invalid asset filename"):
        registry.resolve_asset_path("saas_tech_support", "../pack.yaml")
