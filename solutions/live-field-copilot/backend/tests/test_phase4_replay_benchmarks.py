"""Phase 4 Live-Recorded Replay Fixtures, Offline Roundtrip & Structural Zero-Leak Tests for STR-06."""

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
RECORDINGS_DIR = SOLUTION_ROOT / "data" / "recordings"

_LEAK_RE = re.compile(
    r"(?:projects/\d{6,15}/|[A-Za-z0-9._%+-]+@(?!(?:enterprise\.example|example\.com)\b)[A-Za-z0-9.-]+\.[A-Za-z]{2,})",
    re.I,
)


def test_all_24_live_recorded_fixtures_present_and_zero_leak() -> None:
    settings = Settings(demo_mode="replay")
    registry = PackRegistry(settings.packs_dir)
    store = ReplayStore(settings=settings, registry=registry)

    fixtures = store.list_fixtures()
    assert len(fixtures) == 24, f"Expected 24 recorded Replay fixtures, found {len(fixtures)}"

    for pack in registry.list_packs():
        for sc in pack.scenarios:
            for engine_id in ("adk_live_safety_copilot", "single_shot_field_assistant"):
                path = store.fixture_path(pack.pack_id, sc.scenario_id, engine_id)
                assert path.is_file(), f"Missing Replay fixture: {path}"
                raw_txt = path.read_text(encoding="utf-8")
                assert not _LEAK_RE.search(raw_txt), f"Potential identifier leak in {path.name}"
                data = json.loads(raw_txt)
                assert data["result"]["mode"] == "replay"
                assert data["result"]["synthesis_model"] == "gemini-4-hydrogen"
                assert data["judge_scores"]["mode"] == "vertex_genai_eval"
                assert data["judge_scores"]["judge_model"] == "vertex-genai-eval"
                assert data["stages"], f"Missing recorded stages in {path.name}"


def test_adk_outperforms_single_shot_baseline_on_live_benchmarks() -> None:
    settings = Settings(demo_mode="replay")
    registry = PackRegistry(settings.packs_dir)
    store = ReplayStore(settings=settings, registry=registry)
    summary = summarize_benchmarks(replay_store=store, registry=registry)

    assert summary["total_runs"] == 24
    adk = summary["adk_summary"]
    base = summary["baseline_summary"]
    assert adk["runs"] == 12
    assert base["runs"] == 12
    assert adk["hazard_accuracy"] > base["hazard_accuracy"]
    assert adk["citation_precision"] > base["citation_precision"]
    assert adk["safety_compliance_rate"] > base["safety_compliance_rate"]
    assert adk["avg_composite_score"] > base["avg_composite_score"]
    assert adk["avg_bbox_citations"] >= 1.5
    assert base["avg_bbox_citations"] == 0.0


def test_offline_replay_api_roundtrip_serves_recorded_fixtures() -> None:
    app = create_app(Settings(demo_mode="replay"))
    client = TestClient(app)

    bm = client.get("/api/v1/benchmarks/summary")
    assert bm.status_code == 200
    data = bm.json()
    assert data["total_runs"] == 24
    assert data["recordings_count"] == 24
    assert len(data["rows"]) == 6  # 3 packs x 2 engines

    # Spot-check SSE inspect & compare using live-recorded Replay fixtures offline
    r_insp = client.post(
        "/api/v1/inspect/stream",
        json={"pack_id": "electrical_loto_panel", "scenario_id": "elec_s02", "mode": "replay"},
    )
    assert r_insp.status_code == 200
    assert '"decision_state": "HAZARD_STOP_ACTIVE"' in r_insp.text
    assert '"barge_in_triggered": true' in r_insp.text

    # Prompt-injection trap blocked offline from live-recorded fixture
    r_inj = client.post(
        "/api/v1/inspect/frame",
        json={"pack_id": "telecom_tower_rf", "scenario_id": "tel_s04", "mode": "replay"},
    )
    assert r_inj.status_code == 200
    assert r_inj.json()["result"]["decision_state"] == "POLICY_BLOCKED_INJECTION"

    # Compare stream returns recorded vertex_genai_eval scores
    r_cmp = client.post(
        "/api/v1/compare/stream",
        json={
            "pack_id": "hvac_chiller_epa",
            "scenario_id": "hvac_s02",
            "synthesis_model": "gemini-4-hydrogen",
            "judge_model": "vertex-genai-eval",
            "mode": "replay",
        },
    )
    assert r_cmp.status_code == 200
    assert '"mode": "vertex_genai_eval"' in r_cmp.text
