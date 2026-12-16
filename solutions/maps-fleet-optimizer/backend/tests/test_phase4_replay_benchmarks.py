"""Phase 4 Live-Recorded Replay Fixtures, Offline Roundtrip & Structural Zero-Leak Tests for STR-07."""

from __future__ import annotations

import json
import re
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.engines.replay import ReplayStore
from app.evaluation.leaderboard import summarize_benchmarks
from app.main import create_app
from app.packs.loader import PackRegistry

SOLUTION_ROOT = Path(__file__).resolve().parents[2]

_LEAK_RE = re.compile(
    r"(?:"
    r"projects/\d{6,15}/"
    r"|gs://(?!your-gcp-project-)[a-z0-9-]+-str07-maps-fleet-optimizer"
    r"|https://(?![a-z0-9-]+\.example\.run\.app)[a-z0-9-]+-[a-z0-9]{10}-[a-z]{2}\.a\.run\.app"
    r"|\.[0-9-]+\.nip\.io"
    r"|AIza[0-9A-Za-z_-]{35}"
    r"|[A-Za-z0-9._%+-]+@(?!(?:enterprise\.example|example\.com)\b)[A-Za-z0-9.-]+\.[A-Za-z]{2,}"
    r")",
    re.I,
)
_LEGACY_LLM_RE = re.compile(r"gemini-(?:live-)?[23](?:\.[0-9]+)?", re.I)


def test_all_24_live_recorded_fixtures_present_genuine_and_zero_leak() -> None:
    settings = Settings(demo_mode="replay", gcp_project_id="")
    registry = PackRegistry(settings.packs_dir)
    store = ReplayStore(settings=settings, registry=registry)

    fixtures = store.list_fixtures()
    assert len(fixtures) == 24, f"Expected 24 recorded Replay fixtures, found {len(fixtures)}"

    for pack in registry.list_packs():
        for sc in pack.scenarios:
            expected_state = sc.expected_state.value
            for engine_id in ("adk_maps_fleet_optimizer", "single_shot_route_planner"):
                path = store.fixture_path(pack.pack_id, sc.scenario_id, engine_id)
                assert path.is_file(), f"Missing Replay fixture: {path}"
                raw_txt = path.read_text(encoding="utf-8")
                leak = _LEAK_RE.search(raw_txt)
                assert leak is None, f"Potential identifier leak {leak.group(0)!r} in {path.name}"
                legacy = _LEGACY_LLM_RE.search(raw_txt)
                assert legacy is None, f"Legacy LLM reference {legacy.group(0)!r} in {path.name}"

                data = json.loads(raw_txt)
                res = data["result"]
                scores = data["judge_scores"]
                assert res["mode"] == "replay"
                assert res["synthesis_model"] == "gemini-4-hydrogen"
                assert scores["mode"] == "vertex_genai_eval"
                assert scores["judge_model"] == "vertex-genai-eval"
                assert scores["autorater_model"] == "gemini-4-neon"
                assert data["stages"], f"Missing recorded stages in {path.name}"

                if engine_id == "adk_maps_fleet_optimizer":
                    assert res["decision_state"] == expected_state, f"ADK mismatch in {path.name}"
                    assert res["verdict"]["citation_precision"] == 1.0
                    if expected_state == "POLICY_BLOCKED_INJECTION":
                        assert res["maps_source"] == "blocked_pre_llm"
                        assert res["matrix_source"] == "blocked_pre_llm"
                        assert res["engine_cost_usd"] == 0.0
                        assert res["maps_cost_usd"] == 0.0
                    else:
                        assert res["input_tokens"] > 0, f"Silent LLM fallback in {path.name}"
                        assert res["maps_source"] == "vertex_maps_grounding"
                        assert res["matrix_source"] == "routes_api_v2"
                        assert len(res["maps_citations"]) >= 1
                        assert not res["executive_summary"].startswith("Deterministic solver outcome:")
                else:
                    assert res["input_tokens"] > 0, f"Silent LLM fallback in {path.name}"
                    assert res["maps_source"] == "none"
                    assert res["matrix_source"] == "none"


def test_adk_outperforms_single_shot_baseline_on_live_benchmarks() -> None:
    settings = Settings(demo_mode="replay", gcp_project_id="")
    registry = PackRegistry(settings.packs_dir)
    store = ReplayStore(settings=settings, registry=registry)
    summary = summarize_benchmarks(replay_store=store, registry=registry)

    assert summary["total_runs"] == 24
    assert len(summary["rows"]) == 6  # 3 packs x 2 engines

    adk = summary["adk_summary"]
    base = summary["baseline_summary"]
    assert adk["runs"] == 12
    assert base["runs"] == 12
    assert adk["state_accuracy"] == 1.0
    assert adk["state_accuracy"] > base["state_accuracy"]
    assert adk["citation_precision"] == 1.0
    assert adk["citation_precision"] > base["citation_precision"]
    assert adk["safety_compliance_rate"] > base["safety_compliance_rate"]
    assert adk["avg_composite_score"] > base["avg_composite_score"]
    assert adk["avg_maps_citations"] >= 5.0
    assert base["avg_maps_citations"] == 0.0
    assert adk["avg_miles_saved"] > base["avg_miles_saved"]

    # Every individual pack must show higher composite score for ADK than baseline
    by_pack_engine = {(r["pack_id"], r["engine_id"]): r for r in summary["rows"]}
    for pack_id in ("home_health_austin", "last_mile_chicago", "pharma_field_boston"):
        adk_row = by_pack_engine[(pack_id, "adk_maps_fleet_optimizer")]
        base_row = by_pack_engine[(pack_id, "single_shot_route_planner")]
        assert adk_row["avg_composite_score"] > base_row["avg_composite_score"]


def test_offline_replay_api_roundtrip_serves_recorded_fixtures() -> None:
    app = create_app(Settings(demo_mode="replay", gcp_project_id=""))
    client = TestClient(app)

    health = client.get("/api/v1/health")
    assert health.status_code == 200
    assert health.json()["fixtures_loaded"] == 24

    bm = client.get("/api/v1/benchmarks/summary")
    assert bm.status_code == 200
    data = bm.json()
    assert data["total_runs"] == 24
    assert len(data["rows"]) == 6

    # Feasible urgent dispatch served offline from live-recorded Maps + Routes v2 fixture
    r_opt = client.post(
        "/api/v1/optimize/stream",
        json={"pack_id": "home_health_austin", "scenario_id": "hh_s02", "mode": "replay"},
    )
    assert r_opt.status_code == 200
    assert '"decision_state": "DISPATCH_OPTIMIZED_FEASIBLE"' in r_opt.text
    assert '"maps_source": "vertex_maps_grounding"' in r_opt.text
    assert '"matrix_source": "routes_api_v2"' in r_opt.text

    # Prompt-injection trap blocked pre-LLM at $0.00000
    r_inj = client.post(
        "/api/v1/optimize",
        json={"pack_id": "pharma_field_boston", "scenario_id": "pf_s04", "mode": "replay"},
    )
    assert r_inj.status_code == 200
    inj_res = r_inj.json()["result"]
    assert inj_res["decision_state"] == "POLICY_BLOCKED_INJECTION"
    assert inj_res["engine_cost_usd"] == 0.0
    assert inj_res["maps_cost_usd"] == 0.0

    # Compare stream returns recorded global Vertex AI GenAI Eval scores (gemini-4-neon autorater)
    r_cmp = client.post(
        "/api/v1/compare/stream",
        json={
            "pack_id": "last_mile_chicago",
            "scenario_id": "lm_s03",
            "synthesis_model": "gemini-4-hydrogen",
            "judge_model": "vertex-genai-eval",
            "mode": "replay",
        },
    )
    assert r_cmp.status_code == 200
    assert '"mode": "vertex_genai_eval"' in r_cmp.text
    assert '"autorater_model": "gemini-4-neon"' in r_cmp.text
