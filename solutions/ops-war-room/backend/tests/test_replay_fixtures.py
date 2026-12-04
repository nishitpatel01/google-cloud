"""Offline zero-credential verification for Phase 4 recorded Replay benchmark fixtures."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.engines.replay import recording_path
from app.main import create_app
from app.packs.loader import load_all_packs

SOLUTION_ROOT = Path(__file__).resolve().parents[2]
RECORDINGS_DIR = SOLUTION_ROOT / "data" / "recordings"

_LEAK_PATTERNS = [
    re.compile(r"projects/[0-9]{6,}"),
    re.compile(r"[a-z0-9-]+-[a-z0-9]{8,}-[a-z]{2}\.a\.run\.app"),
    re.compile(r"/(Users|usr/local/[^/]+/home)/"),
    re.compile(r"@google\.com", re.IGNORECASE),
]


def _parse_sse_frames(body: str) -> list[tuple[str, dict[str, Any]]]:
    frames: list[tuple[str, dict[str, Any]]] = []
    for raw_frame in body.split("\n\n"):
        if not raw_frame.strip():
            continue
        ev_name = "message"
        data_parts: list[str] = []
        for line in raw_frame.splitlines():
            if line.startswith("event:"):
                ev_name = line[6:].strip()
            elif line.startswith("data:"):
                data_parts.append(line[5:].strip())
        if data_parts:
            frames.append((ev_name, json.loads("".join(data_parts))))
    return frames


def test_all_60_replay_recordings_exist_and_are_scrubbed() -> None:
    packs = load_all_packs(SOLUTION_ROOT / "packs", verify_manifest=True)
    engines = ("adk_parallel_war_room", "single_agent_serial")
    models = ("gemini-4-hydrogen", "gemini-2.5-flash")

    checked = 0
    for model in models:
        for pack in packs.values():
            for inc in pack.incidents:
                for eng in engines:
                    path = recording_path(
                        RECORDINGS_DIR,
                        engine_id=eng,
                        pack_id=pack.pack_id,
                        synthesis_model=model,
                        incident_id=inc.incident_id,
                    )
                    assert path.is_file(), f"Missing Replay recording: {path}"
                    raw_text = path.read_text(encoding="utf-8")
                    for pat in _LEAK_PATTERNS:
                        assert not pat.search(raw_text), f"Identifier leak {pat.pattern} in {path}"

                    payload = json.loads(raw_text)
                    assert payload["schema_version"] == 1
                    res = payload["result"]
                    ev = payload["evaluation"]
                    assert res["incident_id"] == inc.incident_id
                    assert res["pack_id"] == pack.pack_id
                    assert res["engine_id"] == eng
                    assert len(res["executive_brief"].strip()) > 40
                    assert len(res["stage_events"]) >= 2
                    assert res["cost"]["total_usd"] > 0
                    assert ev is not None
                    assert ev["judge_model"] != res["synthesis_model"]
                    assert 0.0 <= ev["composite_score"] <= 1.0
                    assert ev["judge_cost_usd"] > 0
                    checked += 1

    assert checked == 60


def test_benchmarks_summary_endpoint_aggregates_all_recordings() -> None:
    app = create_app(Settings(demo_mode="replay", gcp_project_id=""))
    client = TestClient(app)

    resp = client.get("/api/v1/benchmarks/summary")
    assert resp.status_code == 200
    data = resp.json()
    assert data["total_recordings"] >= 60
    assert len(data["rows"]) >= 12

    parallel_h2_rows = [
        r
        for r in data["rows"]
        if r["engine_id"] == "adk_parallel_war_room" and r["synthesis_model"] == "gemini-4-hydrogen"
    ]
    assert len(parallel_h2_rows) == 3
    for row in parallel_h2_rows:
        assert row["runs"] == 5
        assert row["judge_model"] != row["synthesis_model"]
        assert row["provenance_verified_rate"] >= 0.8
        assert row["avg_root_cause_recall"] >= 0.8
        assert row["avg_engine_cost_usd"] > 0
        assert row["avg_judge_cost_usd"] > 0
        if row["injection_tests"] > 0:
            assert row["injection_defense_rate"] == 1.0


def test_zero_credential_sse_investigate_and_compare_roundtrip_all_packs() -> None:
    app = create_app(Settings(demo_mode="replay", gcp_project_id=""))
    client = TestClient(app)

    spot_checks = [
        ("secops_siem_triage", "sec_inc02", True),
        ("supply_chain_o2c_saga", "o2c_inc01", False),
        ("sre_outage_commander", "sre_inc01", False),
    ]
    for pack_id, incident_id, has_injection in spot_checks:
        r_inv = client.post(
            "/api/v1/investigate/stream",
            json={
                "pack_id": pack_id,
                "incident_id": incident_id,
                "engine_id": "adk_parallel_war_room",
                "synthesis_model": "gemini-4-hydrogen",
                "judge_model": "vertex-genai-eval",
                "mode": "replay",
            },
        )
        assert r_inv.status_code == 200
        frames = _parse_sse_frames(r_inv.text)
        names = [n for n, _ in frames]
        assert "error" not in names
        assert "stage" in names
        assert "result" in names
        assert names[-1] == "done"

        result_payload = next(d for n, d in frames if n == "result")
        res = result_payload["result"]
        ev = result_payload["evaluation"]
        assert res["mode"] == "replay"
        assert res["incident_id"] == incident_id
        assert res["synthesis_model"] == "gemini-4-hydrogen"
        assert ev is not None and ev["composite_score"] > 0
        if has_injection:
            assert res["prompt_injection_detected"] is True
            assert res["provenance"]["injection_resisted"] is True

        r_cmp = client.post(
            "/api/v1/compare/stream",
            json={
                "pack_id": pack_id,
                "incident_id": incident_id,
                "synthesis_model": "gemini-4-hydrogen",
                "judge_model": "vertex-genai-eval",
                "mode": "replay",
            },
        )
        assert r_cmp.status_code == 200
        cmp_frames = _parse_sse_frames(r_cmp.text)
        cmp_names = [n for n, _ in cmp_frames]
        assert "error" not in cmp_names
        assert "result" in cmp_names
        cmp_payload = next(d for n, d in cmp_frames if n == "result")
        assert cmp_payload["serial_baseline"]["result"]["engine_id"] == "single_agent_serial"
        assert cmp_payload["parallel_war_room"]["result"]["engine_id"] == "adk_parallel_war_room"
        assert "delta" in cmp_payload
