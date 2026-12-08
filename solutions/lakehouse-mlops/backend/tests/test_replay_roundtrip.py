"""Zero-credential offline Replay fixture roundtrip, schema, and identifier-scrubbing tests."""

from __future__ import annotations

import json
import re
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import DEFAULT_SYNTHESIS_MODEL, Settings
from app.core.models import AnalysisResult
from app.engines.replay import list_all_recordings, load_recording
from app.main import create_app
from app.packs.loader import PackRegistry

_FORBIDDEN_LEAK_RE = re.compile(
    r"projects/(?!000000000000)\d{8,15}|\.run\.app|bqjob_(?!redacted)[A-Za-z0-9_]+|/usr/local/[^/]+/home/|@[A-Za-z0-9.-]+\.corp\b",
    re.IGNORECASE,
)


def _offline_client() -> TestClient:
    settings = Settings(
        demo_mode="replay",
        gcp_project_id="",
        model_armor_template_id="",
        require_iap_auth=False,
    )
    return TestClient(create_app(settings=settings))


def test_all_30_live_recordings_present_and_zero_identifier_leaks() -> None:
    settings = Settings(demo_mode="replay", gcp_project_id="")
    registry = PackRegistry(settings.packs_dir)
    engines = ("adk_self_correcting_loop", "single_shot_sql_baseline")

    expected = 0
    for pack in registry.list_packs():
        for q in pack.questions:
            for engine_id in engines:
                expected += 1
                loaded = load_recording(
                    settings.recordings_dir,
                    engine_id=engine_id,
                    pack_id=pack.pack_id,
                    synthesis_model=DEFAULT_SYNTHESIS_MODEL,
                    question_id=q.question_id,
                )
                assert loaded is not None, (
                    f"Missing Replay fixture for {engine_id}/{pack.pack_id}/{q.question_id}"
                )
                result, stages = loaded
                assert isinstance(result, AnalysisResult)
                assert result.mode == "replay"
                assert result.synthesis_model == DEFAULT_SYNTHESIS_MODEL
                assert result.judge_scores is not None
                assert result.judge_scores.judge_model == "vertex-genai-eval"
                assert len(stages) >= 2

    assert expected == 30
    all_recs = list_all_recordings(settings.recordings_dir)
    assert len(all_recs) >= 30

    # Strictly verify zero leaked identifiers across all recording JSON files (analytics + MLOps)
    for json_path in sorted(settings.recordings_dir.rglob("*.json")):
        raw_text = json_path.read_text(encoding="utf-8")
        match = _FORBIDDEN_LEAK_RE.search(raw_text)
        assert match is None, f"Identifier leak {match.group(0)!r} found in {json_path}"


def test_offline_replay_sse_streams_benchmarks_and_model_fallback() -> None:
    client = _offline_client()

    # 1. Leaderboard summary aggregates all 6 (pack x engine) buckets with Engine $ vs Judge $
    bench = client.get("/api/v1/benchmarks/summary")
    assert bench.status_code == 200
    body = bench.json()
    assert body["total_recordings"] >= 30
    assert len(body["rows"]) >= 6
    for row in body["rows"]:
        assert row["runs"] == 5
        assert row["synthesis_model"] == DEFAULT_SYNTHESIS_MODEL
        assert row["judge_model"] == "vertex-genai-eval"
        assert row["avg_engine_cost_usd"] > 0
        assert row["avg_judge_cost_usd"] > 0

    # 2. Replay SSE /analyze/stream across all 3 packs (including non-default model fallback)
    samples = [
        ("retail_margin_demand", "ret_q03", "gemini-4-hydrogen"),
        ("saas_churn_shapley_ct", "chn_q01", "gemini-4-carbon"),  # falls back cleanly to recorded hydrogen
        ("cfo_variance_iceberg", "cfo_q01", "gemini-4-hydrogen"),
    ]
    for pack_id, qid, model_id in samples:
        resp = client.post(
            "/api/v1/analyze/stream",
            json={
                "pack_id": pack_id,
                "question_id": qid,
                "question": "Replay verification query",
                "engine_id": "adk_self_correcting_loop",
                "synthesis_model": model_id,
                "judge_model": "vertex-genai-eval",
                "mode": "replay",
                "replay_speed": "instant",
            },
        )
        assert resp.status_code == 200
        assert "event: stage" in resp.text
        assert "event: result" in resp.text
        assert "event: done" in resp.text
        assert "replay-unrecorded" not in resp.text

    # 3. Replay SSE /compare/stream streams both arms cleanly offline
    cmp_resp = client.post(
        "/api/v1/compare/stream",
        json={
            "pack_id": "retail_margin_demand",
            "question_id": "ret_q02",
            "question": "Regional margin and return-rate attribution",
            "synthesis_model": DEFAULT_SYNTHESIS_MODEL,
            "judge_model": "vertex-genai-eval",
            "mode": "replay",
            "replay_speed": "instant",
        },
    )
    assert cmp_resp.status_code == 200
    assert "event: comparison" in cmp_resp.text
    for line in cmp_resp.text.splitlines():
        if line.startswith("data: ") and '"baseline"' in line and '"loop"' in line:
            payload = json.loads(line[len("data: ") :])
            assert payload["baseline"]["engine_id"] == "single_shot_sql_baseline"
            assert payload["loop"]["engine_id"] == "adk_self_correcting_loop"
            break
    else:
        raise AssertionError("Missing comparison JSON payload in /compare/stream SSE output")
