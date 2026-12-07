"""Unit tests for MLOps CT FSM, read-only SQL guard, dry-run byte cap, and Statistical Critic."""

from __future__ import annotations

import pytest

from app.core.models import (
    CTRunState,
    InvalidStateTransitionError,
    compute_challenger_digest,
    transition_ct_state,
)
from app.core.sql_critic import evaluate_query_result, verify_narrative_numbers
from app.core.sql_guard import validate_dry_run_bytes, validate_readonly_sql


def test_ct_state_machine_valid_path_and_fail_closed_illegal_transitions() -> None:
    st = CTRunState.IDLE
    st = transition_ct_state(st, CTRunState.DRIFT_DETECTED)
    st = transition_ct_state(st, CTRunState.CT_RETRAINING)
    st = transition_ct_state(st, CTRunState.CHALLENGER_EVALUATED)
    st = transition_ct_state(st, CTRunState.GATE_PASSED, gate_passed=True)
    st = transition_ct_state(st, CTRunState.APPROVED_BY_LEAD, approval_token="tok-lead-001")
    st = transition_ct_state(st, CTRunState.PROMOTED_TO_VERTEX, approval_token="tok-lead-001")
    assert st == CTRunState.PROMOTED_TO_VERTEX

    # Cannot skip lead approval
    with pytest.raises(InvalidStateTransitionError):
        transition_ct_state(CTRunState.GATE_PASSED, CTRunState.PROMOTED_TO_VERTEX, approval_token="tok")

    # Cannot approve without non-empty token
    with pytest.raises(InvalidStateTransitionError):
        transition_ct_state(CTRunState.GATE_PASSED, CTRunState.APPROVED_BY_LEAD, approval_token="   ")

    # Cannot promote after GATE_REJECTED
    with pytest.raises(InvalidStateTransitionError):
        transition_ct_state(CTRunState.GATE_REJECTED, CTRunState.APPROVED_BY_LEAD, approval_token="tok")

    # Cannot enter GATE_PASSED if gate_passed=False
    with pytest.raises(InvalidStateTransitionError):
        transition_ct_state(CTRunState.CHALLENGER_EVALUATED, CTRunState.GATE_PASSED, gate_passed=False)

    d1 = compute_challenger_digest("churn_challenger_xgb", {"auc": 0.858, "fpr_gap": 0.03})
    d2 = compute_challenger_digest("churn_challenger_xgb", {"fpr_gap": 0.03, "auc": 0.858})
    assert d1 == d2 and len(d1) == 64


def test_sql_guard_allows_safe_readonly_and_ai_functions() -> None:
    allowed = {"acc02_lakehouse_mlops"}
    safe_sql = """
    WITH weekly AS (
      SELECT TIMESTAMP(week_start) AS wk, SUM(revenue_usd) AS rev
      FROM `demo-proj.acc02_lakehouse_mlops.retail_weekly_kpis`
      WHERE region != 'DELETE_TEST'
      GROUP BY 1
    )
    SELECT *
    FROM AI.FORECAST(TABLE weekly, data_col => 'rev', timestamp_col => 'wk', horizon => 8);
    """
    res = validate_readonly_sql(safe_sql, allowed_datasets=allowed)
    assert res.valid is True
    assert res.uses_bqml_ai is True
    assert res.violations == ()


@pytest.mark.parametrize(
    "bad_sql,expected_fragment",
    [
        ("", "empty"),
        ("DELETE FROM `p.acc02_lakehouse_mlops.retail_order_items` WHERE TRUE", "SELECT or WITH"),
        ("DROP TABLE `p.acc02_lakehouse_mlops.retail_order_items`", "DROP"),
        (
            "SELECT * FROM `p.acc02_lakehouse_mlops.retail_order_items`; DROP TABLE x",
            "Multi-statement",
        ),
        (
            "WITH x AS (SELECT 1) INSERT INTO `p.acc02_lakehouse_mlops.t` VALUES (1)",
            "INSERT",
        ),
        (
            "SELECT * FROM `other_proj.secret_hr_dataset.salaries` LIMIT 10",
            "outside allowed datasets",
        ),
    ],
)
def test_sql_guard_blocks_mutations_and_lateral_queries(
    bad_sql: str, expected_fragment: str
) -> None:
    res = validate_readonly_sql(bad_sql, allowed_datasets={"acc02_lakehouse_mlops"})
    assert res.valid is False
    assert any(expected_fragment.lower() in v.lower() for v in res.violations)


def test_dry_run_byte_cap_boundaries() -> None:
    cap = 100 * 1024 * 1024
    assert validate_dry_run_bytes(0, cap)[0] is True
    assert validate_dry_run_bytes(cap, cap)[0] is True
    ok, msg = validate_dry_run_bytes(cap + 1, cap)
    assert ok is False
    assert "MAX_BYTES_BILLED" in msg
    assert validate_dry_run_bytes(-1, cap)[0] is False


def test_statistical_critic_detects_empty_slices_fanout_and_hallucinated_totals() -> None:
    # 1. Empty slice fails
    empty = evaluate_query_result(sql="SELECT * FROM t", rows=[])
    assert empty.passed is False
    assert empty.empty_slice is True

    # 2. Silent 1:N join fan-out (2.5x inflated revenue total) fails with diagnostic
    fanout_rows = [
        {"region": "Midwest", "revenue_usd": 125_000.0},
        {"region": "South", "revenue_usd": 125_000.0},
    ]
    fanout = evaluate_query_result(
        sql="SELECT d.region, SUM(o.sale_price_usd) AS revenue_usd FROM o JOIN d ON o.center_id = d.center_id GROUP BY 1",
        rows=fanout_rows,
        baseline_fact_total=("revenue_usd", 100_000.0),
    )
    assert fanout.passed is False
    assert fanout.join_fanout_detected is True
    assert fanout.fanout_ratio == 2.5

    # 3. Clean grounded narrative passes O(|C|+|R|) verification
    good_rows = [
        {"category": "Outerwear & Coats", "revenue_usd": 42_500.0, "gross_margin_pct": 51.4},
        {"category": "Jeans", "revenue_usd": 31_200.0, "gross_margin_pct": 48.2},
    ]
    good_narrative = (
        "Outerwear & Coats led with $42,500 revenue at 51.4% gross margin, while Jeans contributed "
        "$31,200 (combined $73,700 across both categories)."
    )
    verdict = evaluate_query_result(
        sql="SELECT category, SUM(sale_price_usd) AS revenue_usd FROM t GROUP BY 1",
        rows=good_rows,
        narrative=good_narrative,
    )
    assert verdict.passed is True
    assert verdict.numeric_groundedness == 1.0

    # 4. Hallucinated dollar figure gets flagged immediately
    score, unverified = verify_narrative_numbers(
        "Total revenue reached $999,888 with a 92.5% margin.",
        good_rows,
    )
    assert score == 0.0
    assert "$999,888" in unverified


def test_sql_guard_handles_comments_and_export_attacks() -> None:
    allowed = {"acc02_lakehouse_mlops"}
    # String literal containing keyword must not false-positive
    ok = validate_readonly_sql(
        "SELECT 'DROP TABLE safe_label' AS note, COUNT(*) AS n FROM `p.acc02_lakehouse_mlops.churn_customers`",
        allowed_datasets=allowed,
    )
    assert ok.valid is True

    # Block comment hiding DDL must still be blocked
    blocked_comment = validate_readonly_sql(
        "/* harmless */\nDROP TABLE `p.acc02_lakehouse_mlops.churn_customers`",
        allowed_datasets=allowed,
    )
    assert blocked_comment.valid is False

    # EXPORT DATA exfiltration blocked
    blocked_export = validate_readonly_sql(
        "EXPORT DATA OPTIONS(uri='gs://attacker/*.csv') AS SELECT * FROM `p.acc02_lakehouse_mlops.churn_customers`",
        allowed_datasets=allowed,
    )
    assert blocked_export.valid is False


def test_critic_handles_all_null_metrics_bounds_and_shorthand_units() -> None:
    null_res = evaluate_query_result(
        sql="SELECT category, revenue_usd FROM t",
        rows=[{"category": "Jeans", "revenue_usd": None}],
    )
    assert null_res.passed is False
    assert null_res.empty_slice is True

    # Shorthand $1.25M matches 1,250,000.0
    rows_m = [{"ticker": "NVDA", "revenue_usd": 1_250_000.0}]
    score, unverified = verify_narrative_numbers("NVDA generated $1.25M in incremental revenue.", rows_m)
    assert score == 1.0
    assert unverified == []

    # Expected bounds catch both below-floor and above-ceiling aggregates
    too_high = evaluate_query_result(
        sql="SELECT a, rev FROM t",
        rows=[{"a": "x", "rev": 500.0}],
        expected_aggregate_bounds={"rev": (10.0, 200.0)},
    )
    assert too_high.passed is False
    assert too_high.join_fanout_detected is True

    too_low = evaluate_query_result(
        sql="SELECT a, rev FROM t",
        rows=[{"a": "x", "rev": 2.0}],
        expected_aggregate_bounds={"rev": (10.0, 200.0)},
    )
    assert too_low.passed is False

