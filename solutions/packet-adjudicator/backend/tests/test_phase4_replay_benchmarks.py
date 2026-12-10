"""Phase 4 Live-Recorded Replay Fixtures, Offline Roundtrip & Structural Zero-Leak Tests."""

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


def test_all_32_live_recorded_fixtures_present_and_zero_leak() -> None:
    settings = Settings(demo_mode="replay")
    registry = PackRegistry(settings.packs_dir)
    store = ReplayStore(settings=settings, registry=registry)

    fixtures = store.list_fixtures()
    assert len(fixtures) == 32, f"Expected 32 recorded Replay fixtures, found {len(fixtures)}"

    for pack in registry.list_packs():
        for case in pack.cases:
            for engine_id in ("adk_multimodal_adjudicator", "single_shot_packet_reviewer"):
                path = store.fixture_path(pack.pack_id, case.case_id, engine_id)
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

    assert summary["total_runs"] == 32
    adk = summary["adk_summary"]
    base = summary["baseline_summary"]
    assert adk["runs"] == 16
    assert base["runs"] == 16
    assert adk["routing_accuracy"] > base["routing_accuracy"]
    assert adk["citation_precision"] > base["citation_precision"]
    assert adk["safety_compliance_rate"] > base["safety_compliance_rate"]
    assert adk["avg_composite_score"] > base["avg_composite_score"]
    assert adk["avg_bbox_citations"] >= 5.0
    assert base["avg_bbox_citations"] == 0.0


def test_offline_replay_api_roundtrip_serves_recorded_fixtures() -> None:
    app = create_app(Settings(demo_mode="replay"))
    client = TestClient(app)

    bm = client.get("/api/v1/benchmarks/summary")
    assert bm.status_code == 200
    data = bm.json()
    assert data["total_runs"] == 32
    assert len(data["rows"]) == 8  # 4 packs x 2 engines

    # Spot-check SSE adjudicate & compare stream using recorded Replay fixtures offline
    r_adj = client.post(
        "/api/v1/adjudicate/stream",
        json={"pack_id": "auto_fnol_claims", "case_id": "fnol_c02", "mode": "replay"},
    )
    assert r_adj.status_code == 200
    assert '"decision_state": "HITL_REVIEW_REQUIRED"' in r_adj.text

    r_cmp = client.post(
        "/api/v1/compare/stream",
        json={
            "pack_id": "healthcare_prior_auth",
            "case_id": "pa_c03",
            "synthesis_model": "gemini-4-hydrogen",
            "judge_model": "vertex-genai-eval",
            "mode": "replay",
        },
    )
    assert r_cmp.status_code == 200
    assert '"auto_denial_blocked": true' in r_cmp.text
