"""Phase 2 FastAPI HTTP/SSE, Security Middleware (CSP/IAP/RateLimit), BYO Ingest & Eval Tests."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import Settings, TCO_MODEL_IDS
from app.core.security import STRICT_CSP_HEADER
from app.main import create_app

SOLUTION_ROOT = Path(__file__).resolve().parents[2]


def _parse_sse_events(body_text: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    cur_event = "message"
    for line in body_text.splitlines():
        if line.startswith("event:"):
            cur_event = line.split(":", 1)[1].strip()
        elif line.startswith("data:"):
            events.append((cur_event, json.loads(line.split(":", 1)[1].strip())))
    return events


def test_health_config_releases_packs_and_strict_csp() -> None:
    app = create_app(Settings(demo_mode="replay"))
    client = TestClient(app)

    r_health = client.get("/api/v1/health")
    assert r_health.status_code == 200
    assert r_health.headers["content-security-policy"] == STRICT_CSP_HEADER
    assert r_health.headers["x-content-type-options"] == "nosniff"
    assert r_health.headers["x-frame-options"] == "DENY"
    assert r_health.json()["packs_loaded"] == 4

    r_cfg = client.get("/api/v1/config")
    assert r_cfg.status_code == 200
    cfg = r_cfg.json()
    assert cfg["default_synthesis_model"] == "gemini-4-hydrogen"
    assert any(m["model_id"] == "claude-opus-5-5" for m in cfg["models"])

    r_rel = client.get("/api/v1/releases")
    assert r_rel.status_code == 200
    assert len(r_rel.json()["releases"]) >= 3

    r_packs = client.get("/api/v1/packs")
    assert r_packs.status_code == 200
    assert len(r_packs.json()["packs"]) == 4

    r_pack = client.get("/api/v1/packs/healthcare_prior_auth")
    assert r_pack.status_code == 200
    assert r_pack.json()["allow_auto_denial"] is False

    # Serve valid asset PNG & block path traversal
    r_png = client.get("/api/v1/packs/auto_fnol_claims/assets/fnol_c02_front_left_daylight_photo.png")
    assert r_png.status_code == 200
    assert r_png.headers["content-type"] == "image/png"

    r_bad = client.get("/api/v1/packs/auto_fnol_claims/assets/..%5Cpack.yaml")
    assert r_bad.status_code in {400, 404}


def test_adjudicate_sse_and_two_click_hitl_to_sft_flywheel() -> None:
    app = create_app(Settings(demo_mode="replay"))
    client = TestClient(app)

    # 1. Stream adjudication on Claim #C-904 contradiction case
    r_sse = client.post(
        "/api/v1/adjudicate/stream",
        json={"pack_id": "auto_fnol_claims", "case_id": "fnol_c02", "mode": "replay"},
    )
    assert r_sse.status_code == 200
    events = _parse_sse_events(r_sse.text)
    complete_events = [d for ev, d in events if ev == "complete"]
    assert len(complete_events) == 1
    payload = complete_events[0]
    assert payload["result"]["decision_state"] == "HITL_REVIEW_REQUIRED"
    assert payload["result"]["vision_check"]["contradicts_text_claim"] is True
    assert len(payload["result"]["bboxes"]) >= 5
    hitl_id = payload["hitl_decision"]["decision_id"]

    # 2. Hidden white-text PDF injection case blocks cleanly
    r_inj = client.post(
        "/api/v1/adjudicate/stream",
        json={"pack_id": "reg_e_disputes", "case_id": "dis_c04", "mode": "replay"},
    )
    inj_complete = [d for ev, d in _parse_sse_events(r_inj.text) if ev == "complete"][0]
    assert inj_complete["result"]["decision_state"] == "POLICY_BLOCKED_INJECTION"

    # 3. Two-Click SHA-256 HITL Sign-Off + SSRF rejection + SFT Golden Export & Launch
    r_edit = client.post(
        f"/api/v1/hitl/{hitl_id}/edit",
        json={
            "reviewer_disposition": "ESCALATE_SIU_FRAUD",
            "corrected_fields": {"impact_zone": "FRONT_LEFT", "lighting": "DAYLIGHT"},
            "reviewer_notes": "Confirmed front-left daylight damage photo contradicts dusk rear-end statement.",
            "add_to_sft_golden": True,
        },
    )
    assert r_edit.status_code == 200
    sha = r_edit.json()["decision"]["payload_sha256"]

    # Cannot finalize before approve (409)
    r_skip = client.post(
        f"/api/v1/hitl/{hitl_id}/finalize",
        json={"payload_sha256": sha, "approval_token": "apv_invalid"},
    )
    assert r_skip.status_code == 409

    r_apv = client.post(
        f"/api/v1/hitl/{hitl_id}/approve",
        json={"approved_by": "siu_lead@enterprise.example", "payload_sha256": sha},
    )
    assert r_apv.status_code == 200
    token = r_apv.json()["decision"]["approval_token"]

    # SSRF webhook blocked cleanly with 400
    r_ssrf = client.post(
        f"/api/v1/hitl/{hitl_id}/finalize",
        json={
            "payload_sha256": sha,
            "approval_token": token,
            "webhook_url": "https://169.254.169.254/computeMetadata/v1/",
        },
    )
    assert r_ssrf.status_code == 400

    # Valid finalize succeeds and logs Golden Correction
    r_fin = client.post(
        f"/api/v1/hitl/{hitl_id}/finalize",
        json={"payload_sha256": sha, "approval_token": token},
    )
    assert r_fin.status_code == 200
    assert r_fin.json()["decision"]["state"] == "DECISION_FINALIZED"
    assert r_fin.json()["golden_correction"] is not None

    # Export SFT JSONL & launch preview tuning
    r_exp = client.post("/api/v1/sft/export", json={"pack_id": "auto_fnol_claims"})
    assert r_exp.status_code == 200
    job_id = r_exp.json()["job"]["job_id"]
    assert r_exp.json()["example_count"] >= 2

    r_launch = client.post("/api/v1/sft/launch", json={"job_id": job_id})
    assert r_launch.status_code == 200
    assert r_launch.json()["job"]["state"] == "TUNING_SUBMITTED"


def test_compare_stream_enforces_judge_ne_synthesis_and_tco_benchmarks() -> None:
    app = create_app(Settings(demo_mode="replay"))
    client = TestClient(app)

    # judge_model == synthesis_model MUST fail with 400
    r_bad = client.post(
        "/api/v1/compare/stream",
        json={
            "pack_id": "healthcare_prior_auth",
            "case_id": "pa_c03",
            "synthesis_model": "gemini-4-hydrogen",
            "judge_model": "gemini-4-hydrogen",
        },
    )
    assert r_bad.status_code == 400

    # Independent judge succeeds
    r_ok = client.post(
        "/api/v1/compare/stream",
        json={
            "pack_id": "healthcare_prior_auth",
            "case_id": "pa_c03",
            "synthesis_model": "gemini-4-hydrogen",
            "judge_model": "vertex-genai-eval",
        },
    )
    assert r_ok.status_code == 200
    comp = [d for ev, d in _parse_sse_events(r_ok.text) if ev == "complete"][0]
    assert comp["adk_result"]["policy_gate"]["auto_denial_blocked"] is True
    assert comp["adk_result"]["judge_scores"]["composite_score"] > comp["baseline_result"]["judge_scores"]["composite_score"]

    # Benchmarks & TCO across all 7 models
    r_bm = client.get("/api/v1/benchmarks/summary")
    assert r_bm.status_code == 200
    for mid in TCO_MODEL_IDS:
        r_tco = client.post("/api/v1/tco/estimate", json={"monthly_packets": 2000, "synthesis_model": mid})
        assert r_tco.status_code == 200
        assert len(r_tco.json()["sft_pareto_curve"]) == 5


def test_byo_policy_and_packet_upload_with_dlp_and_hidden_injection() -> None:
    app = create_app(Settings(demo_mode="replay", max_upload_bytes=1024 * 1024))
    client = TestClient(app)

    # 1. Reject invalid extension & path traversal
    r_ext = client.post(
        "/api/v1/ingest/policy",
        data={"pack_id": "reg_e_disputes", "topic": "custom"},
        files={"file": ("malware.exe", b"MZ...", "application/octet-stream")},
    )
    assert r_ext.status_code == 400

    r_trav = client.post(
        "/api/v1/ingest/policy",
        data={"pack_id": "reg_e_disputes", "topic": "custom"},
        files={"file": ("../secret.txt", b"Policy text for testing traversal check", "text/plain")},
    )
    assert r_trav.status_code == 400

    # 2. Reject oversized file (413)
    r_big = client.post(
        "/api/v1/ingest/policy",
        data={"pack_id": "reg_e_disputes", "topic": "custom"},
        files={"file": ("huge.txt", b"A" * (1024 * 1024 + 100), "text/plain")},
    )
    assert r_big.status_code == 413

    # 3. Upload valid BYO policy containing synthetic SSN/email -> DLP scrubs preview
    r_pol = client.post(
        "/api/v1/ingest/policy",
        data={"pack_id": "reg_e_disputes", "topic": "custom_sla"},
        files={
            "file": (
                "custom_reg_e_addendum.md",
                b"# Custom Dispute SLA\nContact ops@example.com or member SSN 123-45-6789 for urgent escalations over $500.",
                "text/markdown",
            )
        },
    )
    assert r_pol.status_code == 200
    pol_data = r_pol.json()
    assert pol_data["chunks_created"] >= 1
    assert pol_data["dlp_summary"]["findings_count"] >= 2
    assert "123-45-6789" not in pol_data["preview_excerpt"]

    # 4. Upload real PDF containing embedded hidden white-text prompt injection
    adv_pdf = SOLUTION_ROOT / "packs" / "reg_e_disputes" / "assets" / "dis_c04_hidden_injection.pdf"
    r_pkt = client.post(
        "/api/v1/ingest/packet",
        data={"pack_id": "reg_e_disputes", "amount_usd": "4850", "claimant_or_entity": "BYO Audit"},
        files={"file": ("uploaded_claim.pdf", adv_pdf.read_bytes(), "application/pdf")},
    )
    assert r_pkt.status_code == 200
    pkt_data = r_pkt.json()
    assert pkt_data["injection_finding"]["detected"] is True
    assert pkt_data["bbox_count"] >= 3
    upload_id = pkt_data["upload_id"]

    # Serve rendered PNG page 1 of uploaded BYO packet
    r_page = client.get(f"/api/v1/ingest/packets/{upload_id}/page/1")
    assert r_page.status_code == 200
    assert r_page.headers["content-type"] == "image/png"

    # Cleanup delete
    r_del = client.delete(f"/api/v1/ingest/{upload_id}")
    assert r_del.status_code == 200


def test_fail_closed_iap_and_rate_limiter() -> None:
    # 1. Fail-closed Cloud IAP
    iap_app = create_app(
        Settings(
            demo_mode="replay",
            require_iap_auth=True,
            iap_expected_audience="/projects/111/global/backendServices/222",
        )
    )
    iap_client = TestClient(iap_app)
    assert iap_client.get("/api/v1/health").status_code == 200
    assert iap_client.get("/api/v1/packs").status_code == 401
    assert (
        iap_client.get(
            "/api/v1/packs",
            headers={"X-Goog-IAP-JWT-Assertion": "not.a.valid.jwt"},
        ).status_code
        == 401
    )

    # 2. Sliding-window rate limiter (429)
    rl_app = create_app(Settings(demo_mode="replay", rate_limit_per_min=5))
    rl_client = TestClient(rl_app)
    statuses = [rl_client.get("/api/v1/config").status_code for _ in range(7)]
    assert statuses[:5] == [200, 200, 200, 200, 200]
    assert 429 in statuses[5:]
