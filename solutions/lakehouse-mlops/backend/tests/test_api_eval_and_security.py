"""Phase 2 API, security middleware, Cloud DLP ingestion, independent judge & leaderboard tests."""

from __future__ import annotations

import io
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.models import AnalysisResult, CritiqueVerdict, JudgeScores, LoopStatus, SQLTelemetry
from app.engines.replay import save_recording
from app.evaluation.leaderboard import aggregate_benchmarks
from app.main import create_app


def _make_client(**overrides) -> TestClient:
    defaults = {
        "demo_mode": "replay",
        "gcp_project_id": "",
        "require_iap_auth": False,
        "rate_limit_per_min": 200,
    }
    defaults.update(overrides)
    return TestClient(create_app(Settings(**defaults)))


def test_health_meta_and_strict_csp_security_headers() -> None:
    client = _make_client()
    r = client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["solution_id"] == "acc02"
    assert body["packs_loaded"] == 3
    assert "style-src 'self'" in r.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"

    meta = client.get("/api/v1/meta").json()
    assert meta["default_synthesis_model"] == "gemini-4-hydrogen"
    model_ids = {m["model_id"] for m in meta["models"]}
    assert {
        "gemini-4-hydrogen",
        "gemini-4-neon",
        "gemini-4-argon",
        "gemini-4-carbon",
        "claude-opus-5-5",
        "vertex-genai-eval",
    }.issubset(model_ids)


def test_packs_and_schema_endpoints() -> None:
    client = _make_client()
    packs = client.get("/api/v1/packs").json()
    assert len(packs) == 3
    assert sum(len(p["questions"]) for p in packs) == 15

    schema = client.get("/api/v1/packs/retail_margin_demand/schema").json()
    assert any(t["table_name"] == "retail_pos_biglake" and t["is_biglake_parquet"] for t in schema["tables"])
    assert "gross_margin_pct" in schema["metrics_glossary"]["glossary"]

    assert client.get("/api/v1/packs/nonexistent/schema").status_code == 404


def test_analyze_and_compare_guards_and_sse_replay() -> None:
    client = _make_client()

    # Enforce judge_model != synthesis_model (422)
    same_model = client.post(
        "/api/v1/analyze/stream",
        json={
            "pack_id": "retail_margin_demand",
            "question_id": "ret_q01",
            "question": "Compare gross margin by category",
            "synthesis_model": "gemini-4-hydrogen",
            "judge_model": "gemini-4-hydrogen",
        },
    )
    assert same_model.status_code == 422

    # Enforce Live mode blocked when GCP_PROJECT_ID unset (400)
    no_live = client.post(
        "/api/v1/analyze/stream",
        json={
            "pack_id": "retail_margin_demand",
            "question_id": "ret_q01",
            "question": "Compare gross margin by category",
            "mode": "live",
        },
    )
    assert no_live.status_code == 400

    # Reject malicious dataset_override (422)
    bad_ds = client.post(
        "/api/v1/analyze/stream",
        json={
            "pack_id": "retail_margin_demand",
            "question_id": "ret_q01",
            "question": "Compare gross margin by category",
            "dataset_override": "acc02; DROP TABLE x",
        },
    )
    assert bad_ds.status_code == 422

    # Replay stream returns valid SSE framing
    stream = client.post(
        "/api/v1/analyze/stream",
        json={
            "pack_id": "retail_margin_demand",
            "question_id": "ret_q01",
            "question": "Compare gross margin by category",
            "mode": "replay",
            "replay_speed": "instant",
        },
    )
    assert stream.status_code == 200
    assert "event: result" in stream.text
    assert "event: done" in stream.text


def test_notebook_export_endpoint_returns_valid_ipynb() -> None:
    client = _make_client()
    res = AnalysisResult(
        run_id="loop-nb1",
        pack_id="cfo_variance_iceberg",
        question_id="cfo_q01",
        question="Quarterly variance bridge",
        engine_id="adk_self_correcting_loop",
        synthesis_model="gemini-4-hydrogen",
        final_sql="SELECT * FROM `my-proj.acc02_lakehouse_mlops.cfo_edgar_filings_biglake` LIMIT 10",
    )
    resp = client.post(
        "/api/v1/notebook/export",
        json={"result": res.model_dump(), "pack_title": "CFO FP&A Variance"},
    )
    assert resp.status_code == 200
    assert "attachment; filename=" in resp.headers["content-disposition"]
    nb = resp.json()
    assert nb["nbformat"] == 4
    assert len(nb["cells"]) == 4


def test_mlops_shapley_drift_and_two_click_ct_promotion_api() -> None:
    client = _make_client()

    # 1. Recorded live BQML Shapley accounts
    accts_resp = client.get("/api/v1/mlops/accounts?limit=10")
    assert accts_resp.status_code == 200
    accts_body = accts_resp.json()
    assert accts_body["count"] == 10
    assert accts_body["source"] == "recorded_bqml_explain_predict"
    assert accts_body["excluded_protected_features"] == ["gender", "senior_citizen"]

    # 2. CSM save-playbook drafter
    draft = client.post(
        "/api/v1/mlops/csm-draft",
        json={"account": accts_body["accounts"][0], "synthesis_model": "gemini-4-hydrogen"},
    )
    assert draft.status_code == 200
    assert draft.json()["cited_shapley_drivers"]

    # 3. Live PSI drift gauge
    low = client.get("/api/v1/mlops/drift?severity=0.0").json()
    high = client.get("/api/v1/mlops/drift?severity=0.85").json()
    assert low["overall_status"] == "HEALTHY"
    assert high["overall_status"] == "DRIFT_BREACHED"

    # 4. CT retrain -> GATE_PASSED -> fail-closed promote without approval -> approve -> promote
    retrain = client.post("/api/v1/mlops/ct/retrain", json={"drift_psi": high["max_psi"]}).json()
    assert retrain["state"] == "GATE_PASSED"
    run_id = retrain["ct_run_id"]
    sha = retrain["challenger_sha256"]

    blocked_promote = client.post(
        "/api/v1/mlops/ct/promote",
        json={"ct_run_id": run_id, "challenger_sha256": sha, "approval_token": "forged-token-123"},
    )
    assert blocked_promote.status_code == 409

    approved = client.post(
        "/api/v1/mlops/ct/approve",
        json={"ct_run_id": run_id, "challenger_sha256": sha, "approved_by": "mlops_lead"},
    )
    assert approved.status_code == 200
    token = approved.json()["approval_token"]

    promoted = client.post(
        "/api/v1/mlops/ct/promote",
        json={"ct_run_id": run_id, "challenger_sha256": sha, "approval_token": token},
    )
    assert promoted.status_code == 200
    assert promoted.json()["state"] == "PROMOTED_TO_VERTEX"

    # 5. Simulated gate failure blocks approval (409)
    rej = client.post(
        "/api/v1/mlops/ct/retrain",
        json={"drift_psi": 0.30, "simulate_gate_failure": True},
    ).json()
    assert rej["state"] == "GATE_REJECTED"
    bad_apr = client.post(
        "/api/v1/mlops/ct/approve",
        json={"ct_run_id": rej["ct_run_id"], "challenger_sha256": rej["challenger_sha256"]},
    )
    assert bad_apr.status_code == 409


def test_byo_ingestion_dlp_redaction_parquet_and_metrics_validation() -> None:
    client = _make_client()

    # 1. CSV upload with PII gets redacted in preview
    csv_bytes = (
        "account_id,contact_email,ssn,arr_usd\n"
        "A-100,alice@example.com,123-45-6789,45000\n"
        "A-101,bob@example.org,987-65-4321,62000\n"
    ).encode("utf-8")
    r_csv = client.post(
        "/api/v1/ingest/upload",
        files={"file": ("customer_accounts.csv", csv_bytes, "text/csv")},
        data={"load_to_bigquery": "false", "mode": "replay"},
    )
    assert r_csv.status_code == 200
    csv_body = r_csv.json()
    assert csv_body["total_rows"] == 2
    assert csv_body["pii_findings_total"] >= 4
    assert "alice@example.com" not in str(csv_body["preview_rows"])
    assert "123-45-6789" not in str(csv_body["preview_rows"])

    # 2. Apache Parquet upload parses schema cleanly
    tbl = pa.table({"sku": ["SKU-1", "SKU-2"], "margin_usd": [14.5, 22.0]})
    buf = io.BytesIO()
    pq.write_table(tbl, buf)
    r_pq = client.post(
        "/api/v1/ingest/upload",
        files={"file": ("pos_margins.parquet", buf.getvalue(), "application/octet-stream")},
        data={"load_to_bigquery": "false", "mode": "replay"},
    )
    assert r_pq.status_code == 200
    assert r_pq.json()["format"] == "parquet"
    assert r_pq.json()["total_rows"] == 2

    # 3. Path traversal and invalid extension rejected (400)
    r_bad = client.post(
        "/api/v1/ingest/upload",
        files={"file": ("../../etc/passwd.csv", b"a,b\n1,2\n", "text/csv")},
    )
    assert r_bad.status_code == 400
    r_exe = client.post(
        "/api/v1/ingest/upload",
        files={"file": ("payload.exe", b"MZ\x90\x00", "application/octet-stream")},
    )
    assert r_exe.status_code == 400

    # 4. metrics.yaml validation
    good_yaml = (
        "glossary:\n"
        "  net_margin_pct:\n"
        "    formula: 'SAFE_DIVIDE(SUM(margin), SUM(rev)) * 100'\n"
        "    unit: percent\n"
    )
    assert client.post("/api/v1/ingest/validate-metrics", json={"metrics_yaml": good_yaml}).status_code == 200
    assert client.post("/api/v1/ingest/validate-metrics", json={"metrics_yaml": "empty: true"}).status_code == 400


def test_iap_fail_closed_and_rate_limiter() -> None:
    iap_client = _make_client(
        require_iap_auth=True,
        iap_expected_audience="/projects/12345/global/backendServices/67890",
    )
    assert iap_client.get("/health").status_code == 200
    assert iap_client.get("/api/v1/meta").status_code == 401
    assert iap_client.get("/api/v1/meta", headers={"X-Goog-IAP-JWT-Assertion": "bad.jwt.tok"}).status_code == 401

    limited_client = _make_client(rate_limit_per_min=5)
    codes = [limited_client.get("/api/v1/releases").status_code for _ in range(7)]
    assert codes[:5] == [200, 200, 200, 200, 200]
    assert 429 in codes[5:]


def test_tco_api_and_leaderboard_aggregator(tmp_path: Path) -> None:
    client = _make_client()
    for mid in ("gemini-4-hydrogen", "gemini-4-carbon", "claude-opus-5-5"):
        resp = client.post(
            "/api/v1/tco/estimate",
            json={"pack_id": "retail_margin_demand", "monthly_queries": 1000, "synthesis_model": mid},
        )
        assert resp.status_code == 200
        assert resp.json()["tier1_serverless"]["total_monthly_usd"] > 0

    assert (
        client.post(
            "/api/v1/tco/estimate",
            json={"pack_id": "retail_margin_demand", "monthly_queries": 1000, "synthesis_model": "invalid-model"},
        ).status_code
        == 422
    )

    # Verify leaderboard aggregator computes exact split Engine $ vs Judge $
    rec = AnalysisResult(
        run_id="loop-bench-1",
        pack_id="retail_margin_demand",
        question_id="ret_q01",
        question="Margin by category",
        engine_id="adk_self_correcting_loop",
        synthesis_model="gemini-4-hydrogen",
        final_status=LoopStatus.CRITIQUE_PASSED,
        sql_telemetry=SQLTelemetry(sql="SELECT 1", dry_run_bytes_processed=1024, row_count=5),
        rows=[{"category": "Jeans", "revenue_usd": 1000.0}],
        critique=CritiqueVerdict(passed=True, numeric_groundedness=1.0),
        total_latency_ms=8500,
        engine_cost_usd=0.015,
        judge_scores=JudgeScores(
            judge_model="vertex-genai-eval",
            sql_correctness=1.0,
            numeric_groundedness=1.0,
            executive_clarity=0.95,
            composite_score=0.99,
            judge_cost_usd=0.011,
        ),
    )
    save_recording(tmp_path, result=rec, stages=[])
    agg = aggregate_benchmarks(tmp_path)
    assert agg["total_recordings"] == 1
    assert len(agg["rows"]) == 1
    row = agg["rows"][0]
    assert row["avg_engine_cost_usd"] == 0.015
    assert row["avg_judge_cost_usd"] == 0.011
    assert row["avg_composite_score"] == 0.99
