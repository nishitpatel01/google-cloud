"""Unit tests for PSI/JS drift metrics, fairness-by-design CT gates, workflow YAML, and packs."""

from __future__ import annotations

import re
from pathlib import Path

import pyarrow.parquet as pq
import yaml

from app.core.drift_metrics import (
    assert_no_sensitive_features,
    assert_sql_excludes_sensitive_features,
    build_drift_report,
    classify_drift,
    compute_js_divergence,
    compute_psi,
    evaluate_ct_promotion_gate,
)
from app.core.models import DriftStatus, FairnessAudit, FairnessGroupMetric
from app.packs.loader import PackRegistry

SOLUTION_ROOT = Path(__file__).resolve().parents[2]


def test_psi_js_drift_boundaries_and_monotonic_simulator() -> None:
    base = [0.20, 0.25, 0.25, 0.20, 0.10]
    assert compute_psi(base, base) == 0.0
    assert compute_js_divergence(base, base) == 0.0
    assert classify_drift(0.05) == DriftStatus.HEALTHY
    assert classify_drift(0.14) == DriftStatus.DRIFT_WARNING
    assert classify_drift(0.25) == DriftStatus.DRIFT_BREACHED

    monitored = {
        "monthly_charges_usd": {
            "bins": base,
            "labels": ["<$35", "$35-$60", "$60-$80", "$80-$100", "$100+"],
            "drift_direction": "right",
        }
    }
    healthy = build_drift_report(
        pack_id="saas_churn_shapley_ct",
        model_name="churn_champion_xgb",
        baseline_features=monitored,
        severity=0.0,
    )
    breached = build_drift_report(
        pack_id="saas_churn_shapley_ct",
        model_name="churn_champion_xgb",
        baseline_features=monitored,
        severity=0.85,
    )
    assert healthy.overall_status == DriftStatus.HEALTHY
    assert healthy.ct_trigger_recommended is False
    assert breached.overall_status == DriftStatus.DRIFT_BREACHED
    assert breached.ct_trigger_recommended is True
    assert breached.max_psi >= 0.20
    assert 0.0 < breached.avg_js_divergence <= 1.0


def test_fairness_gate_pass_and_reject_cases() -> None:
    fair_audit = FairnessAudit(
        excluded_training_features=["gender", "senior_citizen"],
        max_fpr_gap=0.035,
        max_tpr_gap=0.048,
        passed=True,
        groups=[
            FairnessGroupMetric(
                attribute="gender",
                group="Female",
                sample_count=700,
                positive_rate=0.27,
                false_positive_rate=0.14,
                true_positive_rate=0.78,
            ),
            FairnessGroupMetric(
                attribute="gender",
                group="Male",
                sample_count=710,
                positive_rate=0.26,
                false_positive_rate=0.175,
                true_positive_rate=0.732,
            ),
        ],
    )
    passed = evaluate_ct_promotion_gate(
        champion_model="churn_champion_xgb",
        challenger_model="churn_challenger_xgb",
        champion_roc_auc=0.842,
        challenger_roc_auc=0.856,
        champion_log_loss=0.421,
        challenger_log_loss=0.398,
        fairness_audit=fair_audit,
    )
    assert passed.gate_passed is True
    assert len(passed.challenger_sha256) == 64

    # Reject AUC regression
    regressed = evaluate_ct_promotion_gate(
        champion_model="churn_champion_xgb",
        challenger_model="churn_challenger_xgb",
        champion_roc_auc=0.842,
        challenger_roc_auc=0.810,
        champion_log_loss=0.421,
        challenger_log_loss=0.470,
        fairness_audit=fair_audit,
    )
    assert regressed.gate_passed is False

    # Reject fairness disparity breach
    unfair = fair_audit.model_copy(update={"max_fpr_gap": 0.18, "passed": False})
    rejected_fairness = evaluate_ct_promotion_gate(
        champion_model="churn_champion_xgb",
        challenger_model="churn_challenger_xgb",
        champion_roc_auc=0.842,
        challenger_roc_auc=0.865,
        champion_log_loss=0.421,
        challenger_log_loss=0.388,
        fairness_audit=unfair,
    )
    assert rejected_fairness.gate_passed is False


def test_bqml_training_sql_excludes_protected_attributes() -> None:
    sql_path = SOLUTION_ROOT / "infra" / "sql" / "bqml_churn_training.sql"
    sql = sql_path.read_text(encoding="utf-8")
    assert assert_sql_excludes_sensitive_features(sql) == []
    assert assert_no_sensitive_features(["tenure_months", "gender", "SeniorCitizen"]) == [
        "SeniorCitizen",
        "gender",
    ]


def test_ct_workflow_yaml_valid_and_no_inline_map_expressions() -> None:
    wf_path = SOLUTION_ROOT / "infra" / "workflows" / "acc02-ct-retrain.yaml"
    raw = wf_path.read_text(encoding="utf-8")
    parsed = yaml.safe_load(raw)
    assert "main" in parsed
    # Cloud Workflows forbids inline JSON map literals inside ${...} expressions
    inline_maps = re.findall(r"\$\{[^}]*\{[^}]+\}[^}]*\}", raw)
    assert inline_maps == []


def test_all_three_public_packs_load_and_pass_sha256_manifest_check() -> None:
    registry = PackRegistry(SOLUTION_ROOT / "packs")
    packs = registry.list_packs()
    assert len(packs) == 3
    pack_ids = {p.pack_id for p in packs}
    assert pack_ids == {
        "retail_margin_demand",
        "saas_churn_shapley_ct",
        "cfo_variance_iceberg",
    }

    total_questions = 0
    for pack in packs:
        assert len(pack.questions) == 5
        total_questions += len(pack.questions)
        assert pack.metrics_glossary, f"Missing metrics.yaml for {pack.pack_id}"
        assert registry.verify_manifest_hashes(pack.pack_id) == []

    assert total_questions == 15

    # Verify curated Apache Parquet files are non-empty and readable
    retail_pq = pq.read_table(
        SOLUTION_ROOT / "packs" / "retail_margin_demand" / "corpus" / "retail_order_items.parquet"
    )
    churn_pq = pq.read_table(
        SOLUTION_ROOT / "packs" / "saas_churn_shapley_ct" / "corpus" / "churn_customers.parquet"
    )
    cfo_pq = pq.read_table(
        SOLUTION_ROOT / "packs" / "cfo_variance_iceberg" / "corpus" / "cfo_quarterly_variance.parquet"
    )
    assert retail_pq.num_rows >= 5000
    assert churn_pq.num_rows == 7043
    assert cfo_pq.num_rows >= 60
