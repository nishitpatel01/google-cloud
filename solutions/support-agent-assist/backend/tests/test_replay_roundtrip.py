"""Phase 4 regression tests: 30 live-recorded Replay fixtures roundtrip & strict zero-leak verification."""

from __future__ import annotations

import json
import re
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.engines.replay import list_all_recordings, load_recording
from app.main import create_app
from app.packs.loader import PackRegistry

SOLUTION_ROOT = Path(__file__).resolve().parents[2]
RECORDINGS_DIR = SOLUTION_ROOT / "data" / "recordings"
PACKS_DIR = SOLUTION_ROOT / "packs"

# Structural leak patterns (zero personal literals)
_FORBIDDEN_LEAK_RES = (
    re.compile(r"projects/(?!000000000000)\d{8,15}"),
    re.compile(r"https?://[A-Za-z0-9.-]+\.run\.app"),
    re.compile(r"\bbqjob_(?!redacted)[A-Za-z0-9_]+"),
    re.compile(r"/usr/local/[^/]+/home/"),
    re.compile(r"/(?:Users|home)/(?!user\b)[A-Za-z0-9._-]+/"),
    re.compile(r"\.corp\.google\.com"),
)


def test_all_30_live_recorded_fixtures_present_valid_and_zero_leak() -> None:
    registry = PackRegistry(PACKS_DIR)
    packs = registry.list_packs()
    assert len(packs) == 3

    all_files = sorted(RECORDINGS_DIR.rglob("*.json"))
    assert len(all_files) == 30, f"Expected 30 recorded fixtures (15 tickets x 2 engines), found {len(all_files)}"

    for f in all_files:
        raw_text = f.read_text(encoding="utf-8")
        for pat in _FORBIDDEN_LEAK_RES:
            m = pat.search(raw_text)
            assert m is None, f"Leak pattern {pat.pattern!r} matched {m.group(0)!r} in {f}"

    for pack in packs:
        assert len(pack.tickets) == 5
        for ticket in pack.tickets:
            for engine_id in ("adk_omnichannel_assist", "single_shot_support_bot"):
                loaded = load_recording(
                    RECORDINGS_DIR,
                    engine_id=engine_id,
                    pack_id=pack.pack_id,
                    synthesis_model="gemini-4-hydrogen",
                    ticket_id=ticket.ticket_id,
                )
                assert loaded is not None, f"Missing fixture {engine_id}/{pack.pack_id}/{ticket.ticket_id}"
                res, stages = loaded
                assert res.mode == "replay"
                assert res.synthesis_model == "gemini-4-hydrogen"
                assert res.judge_scores is not None, f"Missing independent judge_scores on {ticket.ticket_id}"
                assert res.judge_scores.judge_model == "vertex-genai-eval"
                assert res.judge_scores.judge_model != res.synthesis_model
                assert len(stages) >= 2

    all_results = list_all_recordings(RECORDINGS_DIR)
    assert len(all_results) == 30


def test_replay_api_streams_recorded_fixtures_and_benchmarks_summary() -> None:
    client = TestClient(create_app(Settings(demo_mode="replay", gcp_project_id="")))

    # 1. Benchmarks summary reflects all 30 real recorded runs
    r_bench = client.get("/api/v1/benchmarks/summary")
    assert r_bench.status_code == 200
    bench = r_bench.json()
    assert bench["total_runs"] == 30
    assert bench["adk_summary"]["runs"] == 15
    assert bench["baseline_summary"]["runs"] == 15
    assert bench["adk_summary"]["citation_precision"] > bench["baseline_summary"]["citation_precision"]
    assert bench["adk_summary"]["avg_composite_score"] > bench["baseline_summary"]["avg_composite_score"]

    # 2. Replay /support/stream serves genuine Vision fixture for tel_t01 with GW-AX6000-PRO OCR
    r_sup = client.post(
        "/api/v1/support/stream",
        json={"pack_id": "telecom_device_vision", "ticket_id": "tel_t01", "speed": "instant"},
    )
    assert r_sup.status_code == 200
    result_data = None
    cur_ev = ""
    for line in r_sup.text.splitlines():
        if line.startswith("event:"):
            cur_ev = line.split(":", 1)[1].strip()
        elif line.startswith("data:") and cur_ev == "result":
            result_data = json.loads(line.split(":", 1)[1].strip())
    assert result_data is not None
    assert result_data["mode"] == "replay"
    assert result_data["vision_diagnostic"] is not None
    assert "GW-AX6000-PRO" in result_data["vision_diagnostic"]["detected_artifact"]

    # 3. Replay /compare/stream serves genuine recorded ADK vs. Baseline comparison + Vertex Eval scores
    r_cmp = client.post(
        "/api/v1/compare/stream",
        json={
            "pack_id": "saas_tech_support",
            "ticket_id": "saas_t02",
            "synthesis_model": "gemini-4-hydrogen",
            "judge_model": "vertex-genai-eval",
            "speed": "instant",
        },
    )
    assert r_cmp.status_code == 200
    cmp_data = None
    cur_ev = ""
    for line in r_cmp.text.splitlines():
        if line.startswith("event:"):
            cur_ev = line.split(":", 1)[1].strip()
        elif line.startswith("data:") and cur_ev == "comparison":
            cmp_data = json.loads(line.split(":", 1)[1].strip())
    assert cmp_data is not None
    assert cmp_data["adk"]["judge_scores"]["judge_model"] == "vertex-genai-eval"
    assert cmp_data["baseline"]["judge_scores"]["judge_model"] == "vertex-genai-eval"
    assert cmp_data["adk"]["routing_state"] == "WARM_HANDOFF_REQUIRED"
