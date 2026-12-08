"""Safe read-only BigQuery runner enforcing AST SQL guard, mandatory dry-run byte cap & labels."""

from __future__ import annotations

import datetime as dt
import decimal
import time
from typing import Any

from app.core.config import Settings
from app.core.gcp_clients import GCPClientPool, run_blocking
from app.core.models import SQLTelemetry
from app.core.pricing import estimate_bq_scan_cost_usd
from app.core.sql_guard import validate_dry_run_bytes, validate_readonly_sql


class SQLPolicyViolationError(ValueError):
    """Raised when generated SQL violates read-only policy, dataset scope, or byte cap."""


def _serialize_cell(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, decimal.Decimal):
        return round(float(value), 4)
    if isinstance(value, (dt.datetime, dt.date)):
        return value.isoformat()
    if isinstance(value, list):
        return [_serialize_cell(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _serialize_cell(v) for k, v in value.items()}
    return str(value)


class SafeBigQueryRunner:
    """Executes strictly read-only GoogleSQL with mandatory dry_run byte estimation & honest cache flags."""

    def __init__(self, settings: Settings, clients: GCPClientPool) -> None:
        self._settings = settings
        self._clients = clients

    def _allowed_datasets(self, extra_datasets: set[str] | None = None) -> set[str]:
        allowed = {
            self._settings.bq_dataset,
            "bigquery-public-data.thelook_ecommerce",
        }
        if extra_datasets:
            allowed.update(d.strip() for d in extra_datasets if d.strip())
        return allowed

    def _run_sync(
        self,
        sql: str,
        *,
        allowed_datasets: set[str],
        max_rows: int,
        use_query_cache: bool,
        component: str,
    ) -> tuple[list[dict[str, Any]], SQLTelemetry]:
        from google.cloud import bigquery

        guard = validate_readonly_sql(sql, allowed_datasets=allowed_datasets)
        if not guard.valid:
            raise SQLPolicyViolationError("; ".join(guard.violations))

        client = self._clients.bigquery()
        labels = self._settings.gcp_labels(component=component)
        cap = self._settings.max_bytes_billed

        # Step 1: Mandatory dry-run cost & syntax validation
        dry_cfg = bigquery.QueryJobConfig(
            dry_run=True,
            use_query_cache=False,
            labels=labels,
        )
        dry_job = client.query(guard.sanitized_sql, job_config=dry_cfg)
        estimated_bytes = int(dry_job.total_bytes_processed or 0)
        ok_bytes, reason = validate_dry_run_bytes(estimated_bytes, cap)
        if not ok_bytes:
            raise SQLPolicyViolationError(reason)

        # Step 2: Live bounded execution with explicit maximum_bytes_billed & honest cache_hit
        t0 = time.perf_counter()
        exec_cfg = bigquery.QueryJobConfig(
            maximum_bytes_billed=cap,
            use_query_cache=use_query_cache,
            labels=labels,
        )
        job = client.query(guard.sanitized_sql, job_config=exec_cfg)
        result_iter = job.result(max_results=max_rows)
        rows = [
            {str(k): _serialize_cell(v) for k, v in dict(row).items()}
            for row in result_iter
        ]
        elapsed_ms = max(1, int((time.perf_counter() - t0) * 1000))
        bytes_billed = int(job.total_bytes_billed or 0)
        cache_hit = bool(job.cache_hit)

        telemetry = SQLTelemetry(
            sql=guard.sanitized_sql,
            dry_run_bytes_processed=estimated_bytes,
            bytes_billed=bytes_billed,
            cache_hit=cache_hit,
            execution_ms=elapsed_ms,
            row_count=len(rows),
            uses_biglake_parquet=guard.uses_biglake_parquet,
            bq_scan_cost_usd=estimate_bq_scan_cost_usd(bytes_billed),
            job_id=str(job.job_id or ""),
        )
        return rows, telemetry

    async def execute_readonly(
        self,
        sql: str,
        *,
        extra_datasets: set[str] | None = None,
        max_rows: int = 250,
        use_query_cache: bool = False,
        component: str = "analyst_sql",
    ) -> tuple[list[dict[str, Any]], SQLTelemetry]:
        """Validate, dry-run byte-cap check, and execute a read-only analytical query."""
        allowed = self._allowed_datasets(extra_datasets)
        return await run_blocking(
            self._run_sync,
            sql,
            allowed_datasets=allowed,
            max_rows=max_rows,
            use_query_cache=use_query_cache,
            component=component,
        )

    async def dry_run_only(
        self,
        sql: str,
        *,
        extra_datasets: set[str] | None = None,
    ) -> tuple[bool, int, str]:
        """Validate SQL syntax & estimated scan bytes without running the query."""
        from google.cloud import bigquery

        allowed = self._allowed_datasets(extra_datasets)
        guard = validate_readonly_sql(sql, allowed_datasets=allowed)
        if not guard.valid:
            return False, 0, "; ".join(guard.violations)

        def _dry() -> tuple[bool, int, str]:
            client = self._clients.bigquery()
            labels = self._settings.gcp_labels(component="sql_dry_run")
            cfg = bigquery.QueryJobConfig(
                dry_run=True,
                use_query_cache=False,
                labels=labels,
            )
            job = client.query(guard.sanitized_sql, job_config=cfg)
            est = int(job.total_bytes_processed or 0)
            ok, msg = validate_dry_run_bytes(est, self._settings.max_bytes_billed)
            return ok, est, msg

        try:
            return await run_blocking(_dry)
        except Exception as exc:
            return False, 0, str(exc)

    async def fetch_fact_baseline_total(
        self,
        table_name: str,
        metric_expr: str,
        *,
        where_clause: str = "TRUE",
        dataset_override: str | None = None,
    ) -> float | None:
        """Compute lightweight base-fact aggregate total for deterministic anti-fan-out auditing."""
        if not self._settings.live_capable:
            return None
        ds = dataset_override or self._settings.bq_dataset
        proj = self._clients.project_id
        sql = f"SELECT SUM({metric_expr}) AS base_total FROM `{proj}.{ds}.{table_name}` WHERE {where_clause}"
        try:
            rows, _ = await self.execute_readonly(
                sql,
                extra_datasets={ds},
                max_rows=1,
                use_query_cache=True,
                component="fanout_baseline",
            )
            if rows and rows[0].get("base_total") is not None:
                return float(rows[0]["base_total"])
        except Exception:
            return None
        return None
