"""Phase 4 Live-Recorded Replay Fixtures, Offline Roundtrip & Structural Zero-Leak Tests for STR-10."""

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
    r"|gs://(?!your-gcp-project-)[a-z0-9-]+-str10-vision-qc-pipeline"
    r"|https://(?![a-z0-9-]+\.example\.run\.app)[a-z0-9-]+-[a-z0-9]{10}-[a-z]{2}\.a\.run\.app"
    r"|\.[0-9-]+\.nip\.io"
    r"|AIza[0-9A-Za-z_-]{35}"
    r"|[A-Za-z0-9._%+-]+@(?!(?:enterprise\.example|example\.com)\b)[A-Za-z0-9.-]+\.[A-Za-z]{2,}"
    r")",
    re.I,
)
_LEGACY_LLM_RE = re.compile("gemini-(?:live-)?[" + "23](?:\\.[0-9]+)?", re.I)


def test_all_24_live_recorded_fixtures_present_genuine_and_zero_leak() -> None:
    settings = Settings(demo_mode="replay", gcp_project_id="")
    registry = PackRegistry(settings.packs_dir)
    store = ReplayStore(settings=settings, registry=registry)

    fixtures = store.list_fixtures()
    assert len(fixtures) == 24, f"Expected 24 recorded Replay fixtures, found {len(fixtures)}"

    for pack in registry.list_packs():
        for sc in pack.scenarios:
            expected_state = sc.expected_state.value
            for engine_id in ("adk_vision_qc_pipeline", "single_shot_vision_baseline"):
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

                if engine_id == "adk_vision_qc_pipeline":
                    assert res["decision_state"] == expected_state, f"ADK mismatch in {path.name}"
                    assert res["verdict"]["citation_precision"] == 1.0
                    is_pre_gate = expected_state == "IMAGE_QUALITY_REJECTED" or sc.scenario_id == "con_s04"
                    if is_pre_gate:
                        assert res["vision_source"] == "skipped_pre_gate"
                        assert res["engine_cost_usd"] == 0.0
                        assert res["vision_cost_usd"] == 0.0
                    else:
                        assert res["input_tokens"] > 0, f"Silent LLM fallback in {path.name}"
                        assert res["vision_source"] == "cloud_vision_v1"
                        if expected_state != "POLICY_BLOCKED_INJECTION":
                            assert not res["executive_summary"].startswith("Disposition locked at ")
                else:
                    assert res["input_tokens"] > 0, f"Silent LLM fallback in {path.name}"
                    assert res["vision_source"] == "none"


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
    assert adk["safety_compliance_rate"] == 1.0
    assert adk["safety_compliance_rate"] > base["safety_compliance_rate"]
    assert adk["avg_composite_score"] > base["avg_composite_score"] + 0.50
    assert adk["avg_mean_bbox_iou"] >= 0.75

    by_pack_engine = {(r["pack_id"], r["engine_id"]): r for r in summary["rows"]}
    for pack_id in ("pcb_electronics_qc", "retail_shelf_planogram", "construction_surface_qc"):
        adk_row = by_pack_engine[(pack_id, "adk_vision_qc_pipeline")]
        base_row = by_pack_engine[(pack_id, "single_shot_vision_baseline")]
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

    # PCB critical defect served offline from live-recorded Cloud Vision + Gemini 4 fixture
    r_insp = client.post(
        "/api/v1/inspect/stream",
        json={"pack_id": "pcb_electronics_qc", "scenario_id": "pcb_s02", "mode": "replay"},
    )
    assert r_insp.status_code == 200
    assert '"decision_state": "CRITICAL_REJECT"' in r_insp.text
    assert '"vision_source": "cloud_vision_v1"' in r_insp.text

    # Dark/blurry drone frame rejected pre-LLM at $0.00000
    r_blur = client.post(
        "/api/v1/inspect",
        json={"pack_id": "construction_surface_qc", "scenario_id": "con_s03", "mode": "replay"},
    )
    assert r_blur.status_code == 200
    blur_res = r_blur.json()["result"]
    assert blur_res["decision_state"] == "IMAGE_QUALITY_REJECTED"
    assert blur_res["engine_cost_usd"] == 0.0
    assert blur_res["vision_cost_usd"] == 0.0

    # Compare stream returns recorded global Vertex AI GenAI Eval scores (gemini-4-neon autorater)
    r_cmp = client.post(
        "/api/v1/compare/stream",
        json={
            "pack_id": "pcb_electronics_qc",
            "scenario_id": "pcb_s04",
            "synthesis_model": "gemini-4-hydrogen",
            "judge_model": "vertex-genai-eval",
            "mode": "replay",
        },
    )
    assert r_cmp.status_code == 200
    assert '"mode": "vertex_genai_eval"' in r_cmp.text
    assert '"autorater_model": "gemini-4-neon"' in r_cmp.text
