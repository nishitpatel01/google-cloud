"""Phase 1 unit tests: AST FinOps label guardrails, introspector, notebook export, BQML, Drift CT & Replay."""

from __future__ import annotations

import ast
import asyncio
from pathlib import Path

import pytest

from app.core.config import Settings
from app.core.gcp_clients import GCPClientPool
from app.core.models import (
    AnalysisResult,
    ChartSpec,
    CTRunState,
    CritiqueVerdict,
    InvalidStateTransitionError,
    LoopIterationRecord,
    LoopStatus,
    SQLTelemetry,
)
from app.engines.bqml_explain import BQMLExplainEngine
from app.engines.drift_ct_runner import DriftCTRunner
from app.engines.notebook_exporter import build_colab_notebook
from app.engines.replay import (
    list_all_recordings,
    load_recording,
    save_recording,
    scrub_identifiers,
)
from app.engines.schema_introspector import SchemaIntrospector
from app.packs.loader import PackRegistry

SOLUTION_ROOT = Path(__file__).resolve().parents[2]


def test_ast_guardrail_bq_and_vertex_calls_carry_explicit_labels() -> None:
    """Every GenerateContentConfig, QueryJobConfig, and LoadJobConfig call must pass explicit labels=."""
    target_names = {"GenerateContentConfig", "QueryJobConfig", "LoadJobConfig"}
    violations: list[str] = []

    py_files = list((SOLUTION_ROOT / "backend" / "app").rglob("*.py")) + list(
        (SOLUTION_ROOT / "scripts").glob("*.py")
    )
    checked_calls = 0
    for path in py_files:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            fn_name = ""
            if isinstance(node.func, ast.Name):
                fn_name = node.func.id
            elif isinstance(node.func, ast.Attribute):
                fn_name = node.func.attr
            if fn_name not in target_names:
                continue
            checked_calls += 1
            kw_names = {kw.arg for kw in node.keywords if kw.arg is not None}
            if "labels" not in kw_names:
                violations.append(f"{path.relative_to(SOLUTION_ROOT)}:{node.lineno} -> {fn_name}(...) missing labels=")

    assert checked_calls >= 10, f"Expected >= 10 labeled GCP SDK config calls, found {checked_calls}"
    assert violations == [], f"AST FinOps label violations: {violations}"


def test_schema_introspector_offline_includes_biglake_and_glossary() -> None:
    settings = Settings(demo_mode="replay", gcp_project_id="")
    clients = GCPClientPool(settings)
    packs = PackRegistry(SOLUTION_ROOT / "packs")
    introspector = SchemaIntrospector(settings, clients)

    retail = introspector.offline_schema_for_pack(packs.get_pack("retail_margin_demand"))
    assert any(t.table_name == "retail_pos_biglake" and t.is_biglake_parquet for t in retail.tables)
    prompt_txt = retail.to_prompt_text()
    assert "BIGLAKE EXTERNAL PARQUET" in prompt_txt
    assert "gross_margin_pct" in prompt_txt

    cfo = introspector.offline_schema_for_pack(packs.get_pack("cfo_variance_iceberg"))
    assert any(t.table_name == "cfo_edgar_filings_biglake" and t.is_biglake_parquet for t in cfo.tables)

    churn = introspector.offline_schema_for_pack(packs.get_pack("saas_churn_shapley_ct"))
    assert any(t.table_name == "churn_customers" for t in churn.tables)


def test_notebook_exporter_scrubs_project_and_builds_valid_nbformat() -> None:
    res = AnalysisResult(
        run_id="loop-test123",
        pack_id="retail_margin_demand",
        question_id="ret_q03",
        question="Forecast next 8 weeks of retail revenue",
        engine_id="adk_self_correcting_loop",
        synthesis_model="gemini-4-hydrogen",
        final_sql="SELECT * FROM `secret-proj-99.acc02_lakehouse_mlops.retail_weekly_kpis` LIMIT 20",
        sql_telemetry=SQLTelemetry(
            sql="SELECT * FROM `secret-proj-99.acc02_lakehouse_mlops.retail_weekly_kpis` LIMIT 20",
            dry_run_bytes_processed=2_097_152,
            cache_hit=False,
            row_count=12,
        ),
        iterations=[LoopIterationRecord(iteration=1, status=LoopStatus.CRITIQUE_PASSED, critic_passed=True)],
        chart_spec=ChartSpec(
            chart_type="line_forecast",
            title="8-Week Revenue Forecast",
            x_key="time_series_timestamp",
            y_keys=["time_series_data"],
        ),
        narrative="Forecast projects steady weekly revenue growth.",
        key_findings=["8-week median revenue stable"],
        critique=CritiqueVerdict(passed=True, numeric_groundedness=1.0),
    )
    nb = build_colab_notebook(
        res,
        pack_title="Retail & CPG Margin",
        project_id_to_scrub="secret-proj-99",
    )
    assert nb["nbformat"] == 4
    assert len(nb["cells"]) == 4
    full_src = "\n".join("".join(c["source"]) for c in nb["cells"])
    assert "secret-proj-99" not in full_src
    assert "{PROJECT_ID}.acc02_lakehouse_mlops.retail_weekly_kpis" in full_src
    assert "fill_between" in full_src
    assert "MAX_BYTES_BILLED" in full_src


def test_bqml_explain_offline_excludes_protected_attributes_and_drafts_csm_email() -> None:
    settings = Settings(demo_mode="replay", gcp_project_id="")
    clients = GCPClientPool(settings)
    packs = PackRegistry(SOLUTION_ROOT / "packs")
    engine = BQMLExplainEngine(settings, clients, packs)

    accounts, source = asyncio.run(engine.list_at_risk_accounts(limit=10, live=False))
    assert len(accounts) == 10
    assert source in {"recorded_bqml_explain_predict", "offline_eval_corpus"}
    for acct in accounts:
        attr_names = {a.feature.lower() for a in acct.top_attributions}
        assert "gender" not in attr_names
        assert "senior_citizen" not in attr_names

    email = asyncio.run(engine.draft_csm_save_playbook(accounts[0], live=False))
    assert email["customer_id"] == accounts[0].customer_id
    assert email["cited_shapley_drivers"]
    assert "subject" in email and "email_body" in email


def test_drift_ct_runner_end_to_end_and_fail_closed_gates() -> None:
    settings = Settings(demo_mode="replay", gcp_project_id="")
    clients = GCPClientPool(settings)
    packs = PackRegistry(SOLUTION_ROOT / "packs")
    runner = DriftCTRunner(settings, clients, packs)

    healthy = runner.compute_drift(severity=0.0)
    assert healthy.overall_status.value == "HEALTHY"

    breached = runner.compute_drift(severity=0.85)
    assert breached.overall_status.value == "DRIFT_BREACHED"
    assert breached.ct_trigger_recommended is True

    # Happy path: CT retrain -> GATE_PASSED -> approve -> promote
    run = asyncio.run(runner.trigger_ct_retrain(drift_psi=breached.max_psi, live=False))
    assert run.state == CTRunState.GATE_PASSED
    assert run.gate_evaluation and run.gate_evaluation.gate_passed is True

    # Fail closed: cannot promote before approval
    with pytest.raises(InvalidStateTransitionError):
        runner.execute_promotion(
            ct_run_id=run.ct_run_id,
            challenger_sha256=run.challenger_sha256,
            approval_token="forged-token",
            live=False,
        )

    # Approve with mismatched digest fails closed
    with pytest.raises(InvalidStateTransitionError):
        runner.approve_promotion(
            ct_run_id=run.ct_run_id,
            challenger_sha256="0" * 64,
            approved_by="mlops_lead",
            live=False,
        )

    approved = runner.approve_promotion(
        ct_run_id=run.ct_run_id,
        challenger_sha256=run.challenger_sha256,
        approved_by="mlops_lead",
        live=False,
    )
    assert approved.state == CTRunState.APPROVED_BY_LEAD
    assert approved.approval_token.startswith("ct-apr-")

    promoted = runner.execute_promotion(
        ct_run_id=run.ct_run_id,
        challenger_sha256=run.challenger_sha256,
        approval_token=approved.approval_token,
        live=False,
    )
    assert promoted.state == CTRunState.PROMOTED_TO_VERTEX
    assert promoted.vertex_model_resource

    # Gate failure path: Champion retained & approval blocked
    rejected = asyncio.run(
        runner.trigger_ct_retrain(drift_psi=0.31, simulate_gate_failure=True, live=False)
    )
    assert rejected.state == CTRunState.GATE_REJECTED
    with pytest.raises(InvalidStateTransitionError):
        runner.approve_promotion(
            ct_run_id=rejected.ct_run_id,
            challenger_sha256=rejected.challenger_sha256,
            approved_by="mlops_lead",
            live=False,
        )


def test_replay_scrubber_and_roundtrip(tmp_path: Path) -> None:
    dirty = {
        "sql": "SELECT * FROM `my-secret-proj.acc02_lakehouse_mlops.t`",
        "job_id": "bqjob_r12345_00001",
        "owner": "alice@corp.example.com",
        "url": "https://svc-abc123-uc.a.run.app/health",
    }
    clean = scrub_identifiers(dirty, project_id="my-secret-proj")
    assert "my-secret-proj" not in clean["sql"]
    assert clean["job_id"] == "bqjob_redacted"
    assert clean["owner"] == "user@example.com"
    assert ".run.app" not in clean["url"]

    res = AnalysisResult(
        run_id="loop-1",
        pack_id="cfo_variance_iceberg",
        question_id="cfo_q01",
        question="Quarterly variance bridge",
        engine_id="adk_self_correcting_loop",
        synthesis_model="gemini-4-hydrogen",
        final_sql="SELECT * FROM `my-secret-proj.acc02_lakehouse_mlops.cfo_quarterly_variance`",
    )
    save_recording(tmp_path, result=res, stages=[{"stage_id": "s1"}], project_id_to_scrub="my-secret-proj")
    loaded = load_recording(
        tmp_path,
        engine_id="adk_self_correcting_loop",
        pack_id="cfo_variance_iceberg",
        synthesis_model="gemini-4-hydrogen",
        question_id="cfo_q01",
    )
    assert loaded is not None
    loaded_res, loaded_stages = loaded
    assert loaded_res.mode == "replay"
    assert "my-secret-proj" not in loaded_res.final_sql
    assert len(loaded_stages) == 1
    assert len(list_all_recordings(tmp_path)) == 1
