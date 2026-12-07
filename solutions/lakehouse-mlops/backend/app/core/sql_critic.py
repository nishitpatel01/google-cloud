"""Deterministic Statistical Critic: anti-join-fan-out & O(|C|+|R|) numeric grounding (Invariant I2)."""

from __future__ import annotations

import math
import re
from typing import Any

from app.core.models import CritiqueVerdict

_NARRATIVE_NUMBER_RE = re.compile(
    r"(?<!\w)(\$?\d{1,3}(?:,\d{3})+(?:\.\d+)?|\$?\d+\.\d+%?|\$\d+(?:\.\d+)?[KMB]?|\d+(?:\.\d+)?%)(?!\w)"
)
_JOIN_RE = re.compile(r"\bJOIN\b", re.IGNORECASE)


def _to_float(val: Any) -> float | None:
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, (int, float)):
        f = float(val)
        return None if (math.isnan(f) or math.isinf(f)) else f
    if isinstance(val, str):
        cleaned = val.strip().replace(",", "").replace("$", "").replace("%", "")
        try:
            f = float(cleaned)
            return None if (math.isnan(f) or math.isinf(f)) else f
        except ValueError:
            return None
    return None


def _parse_narrative_token(token: str) -> list[float]:
    """Parse a formatted currency/percentage token into candidate raw float magnitudes."""
    raw = token.strip()
    is_pct = raw.endswith("%")
    mult = 1.0
    core = raw.lstrip("$").rstrip("%").replace(",", "")
    if core.endswith("B"):
        mult = 1e9
        core = core[:-1]
    elif core.endswith("M"):
        mult = 1e6
        core = core[:-1]
    elif core.endswith("K"):
        mult = 1e3
        core = core[:-1]
    try:
        v = float(core) * mult
    except ValueError:
        return []
    candidates = [v]
    if is_pct:
        candidates.append(v / 100.0)
    return candidates


def verify_narrative_numbers(
    narrative: str,
    rows: list[dict[str, Any]],
    *,
    rel_tol: float = 0.02,
) -> tuple[float, list[str]]:
    """Verify cited numeric figures in narrative against SQL result cells in O(|C| + |R|).

    Builds a flat numeric index of all cell values, column sums, and percentage equivalents
    so every cited metric is checked without O(N^2) table re-scans.
    """
    tokens = _NARRATIVE_NUMBER_RE.findall(narrative or "")
    if not tokens:
        return 1.0, []
    if not rows:
        return 0.0, tokens

    # Pre-index all numeric cell values + column totals in O(|R| * cols)
    indexed_values: list[float] = []
    col_sums: dict[str, float] = {}
    for row in rows:
        for k, v in row.items():
            fv = _to_float(v)
            if fv is not None:
                indexed_values.append(abs(fv))
                col_sums[k] = col_sums.get(k, 0.0) + fv
    for total in col_sums.values():
        indexed_values.append(abs(total))
    indexed_values.append(float(len(rows)))

    # Sort unique rounded buckets for fast binary/tolerance lookup
    indexed_values.sort()

    def _matches(cand: float) -> bool:
        target = abs(cand)
        if target == 0.0:
            return any(v == 0.0 for v in indexed_values)
        # Check scaled representations (e.g., millions / billions / percentages)
        scaled_targets = (target, target * 100.0, target / 100.0, target / 1e6, target / 1e9)
        for st in scaled_targets:
            lo, hi = 0, len(indexed_values) - 1
            while lo <= hi:
                mid = (lo + hi) // 2
                mv = indexed_values[mid]
                if math.isclose(mv, st, rel_tol=rel_tol, abs_tol=0.05):
                    return True
                if mv < st:
                    lo = mid + 1
                else:
                    hi = mid - 1
        return False

    unverified: list[str] = []
    for tok in tokens:
        cands = _parse_narrative_token(tok)
        if not cands:
            continue
        if not any(_matches(c) for c in cands):
            unverified.append(tok)

    grounded = max(0.0, (len(tokens) - len(unverified)) / len(tokens))
    return round(grounded, 4), unverified


def evaluate_query_result(
    *,
    sql: str,
    rows: list[dict[str, Any]],
    narrative: str = "",
    expected_aggregate_bounds: dict[str, tuple[float, float]] | None = None,
    baseline_fact_total: tuple[str, float] | None = None,
    fanout_tolerance: float = 1.05,
) -> CritiqueVerdict:
    """Deterministic statistical critique checking empty slices, 1:N join fan-out, and grounding."""
    diagnostics: list[str] = []
    empty_slice = len(rows) == 0
    if empty_slice:
        diagnostics.append(
            "Query returned 0 rows. Relax date/category filters or inspect exact categorical values in schema."
        )
        return CritiqueVerdict(
            passed=False,
            empty_slice=True,
            numeric_groundedness=0.0 if narrative else 1.0,
            diagnostics=diagnostics,
        )

    # Check if every numeric value across all rows is NULL
    has_non_null_metric = False
    for row in rows:
        for val in row.values():
            if _to_float(val) is not None:
                has_non_null_metric = True
                break
        if has_non_null_metric:
            break
    if not has_non_null_metric:
        diagnostics.append(
            "Query returned rows with no non-NULL numeric metrics; verify column names and SAFE_DIVIDE guards."
        )
        return CritiqueVerdict(
            passed=False,
            empty_slice=True,
            numeric_groundedness=0.0,
            diagnostics=diagnostics,
        )

    # Anti-join-fan-out check: compare summed target column against base fact table total
    join_fanout_detected = False
    fanout_ratio: float | None = None
    has_join = bool(_JOIN_RE.search(sql or ""))

    if baseline_fact_total is not None:
        metric_col, base_total = baseline_fact_total
        if base_total > 0:
            observed_sum = sum(
                fv for r in rows if (fv := _to_float(r.get(metric_col))) is not None
            )
            if observed_sum > 0:
                ratio = observed_sum / base_total
                if ratio > fanout_tolerance and has_join:
                    join_fanout_detected = True
                    fanout_ratio = round(ratio, 3)
                    diagnostics.append(
                        f"Join fan-out detected on `{metric_col}`: query total ({observed_sum:,.2f}) "
                        f"is {ratio:.2f}x the base fact total ({base_total:,.2f}). "
                        "Pre-aggregate child/dimension tables inside a CTE before joining."
                    )

    if expected_aggregate_bounds:
        for col, (lo_bound, hi_bound) in expected_aggregate_bounds.items():
            vals = [fv for r in rows if (fv := _to_float(r.get(col))) is not None]
            if not vals:
                continue
            col_sum = sum(vals)
            if col_sum > hi_bound:
                join_fanout_detected = True
                fanout_ratio = round(col_sum / hi_bound, 3) if hi_bound > 0 else None
                diagnostics.append(
                    f"Aggregate `{col}` ({col_sum:,.2f}) exceeded expected ceiling ({hi_bound:,.2f}); "
                    "likely 1:N join duplication."
                )
            elif col_sum < lo_bound:
                diagnostics.append(
                    f"Aggregate `{col}` ({col_sum:,.2f}) fell below expected floor ({lo_bound:,.2f}); "
                    "verify filter predicates."
                )

    groundedness, unverified = verify_narrative_numbers(narrative, rows)
    if narrative and groundedness < 0.85:
        diagnostics.append(
            f"Narrative numeric groundedness ({groundedness:.0%}) below 85% floor; "
            f"unverified figures: {', '.join(unverified[:5])}."
        )

    passed = (
        not empty_slice
        and not join_fanout_detected
        and len(diagnostics) == 0
    )
    return CritiqueVerdict(
        passed=passed,
        empty_slice=empty_slice,
        join_fanout_detected=join_fanout_detected,
        fanout_ratio=fanout_ratio,
        numeric_groundedness=groundedness,
        unverified_numbers=unverified,
        diagnostics=diagnostics,
    )
