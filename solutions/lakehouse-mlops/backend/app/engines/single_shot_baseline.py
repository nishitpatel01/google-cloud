"""Single-Shot NL2SQL Baseline (zero metrics.yaml rules, zero LoopAgent retries, zero fan-out critic)."""

from __future__ import annotations

import json
import time
import uuid
from datetime import datetime, timezone
from typing import Any

from google.genai import types

from app.core.config import DEFAULT_SYNTHESIS_MODEL, MODEL_CATALOG, Settings
from app.core.gcp_clients import GCPClientPool, run_blocking
from app.core.models import (
    AnalysisResult,
    CritiqueVerdict,
    LoopIterationRecord,
    LoopStatus,
    SQLTelemetry,
)
from app.core.pricing import estimate_llm_cost_usd
from app.core.sql_critic import evaluate_query_result
from app.core.stage_emitter import StageEmitter
from app.engines.adk_analyst_loop import (
    _baseline_check_spec,
    _extract_json_obj,
    _infer_chart_spec,
    _thinking_config_for,
)
from app.engines.safe_bq_runner import SQLPolicyViolationError, SafeBigQueryRunner
from app.engines.schema_introspector import SchemaIntrospector
from app.packs.loader import PackDefinition


class SingleShotSQLBaselineEngine:
    """Traditional single-pass NL2SQL baseline for head-to-head /compare benchmarking."""

    def __init__(
        self,
        settings: Settings,
        clients: GCPClientPool,
        introspector: SchemaIntrospector,
        bq_runner: SafeBigQueryRunner,
    ) -> None:
        self._settings = settings
        self._clients = clients
        self._introspector = introspector
        self._bq_runner = bq_runner

    async def run(
        self,
        *,
        pack: PackDefinition,
        question_id: str,
        question: str,
        synthesis_model: str = DEFAULT_SYNTHESIS_MODEL,
        dataset_override: str | None = None,
        preferred_chart_type: str = "bar",
        question_title: str = "",
        emitter: StageEmitter | None = None,
    ) -> AnalysisResult:
        t0 = time.perf_counter()
        em = emitter or StageEmitter()
        run_id = f"base-{uuid.uuid4().hex[:10]}"

        # Baseline gets only raw table names (no metrics.yaml glossary, no join rules, no retries)
        schema_snap = await self._introspector.introspect(
            pack, dataset_override=dataset_override, live=True
        )
        raw_tables_only = "\n".join(
            f"- `{schema_snap.project_placeholder}.{schema_snap.dataset_id}.{t.table_name}`: "
            + ", ".join(c.name for c in t.columns)
            for t in schema_snap.tables
        )

        h1 = await em.start(
            "baseline_sql_gen",
            "Single-Shot SQL Generation (No Glossary / No Retries)",
            service=f"Vertex AI ({synthesis_model})",
            agent_node="baseline_sql",
            iteration=1,
        )

        spec = MODEL_CATALOG[synthesis_model]
        labels = self._settings.gcp_labels(component="single_shot_baseline")
        prompt = (
            f"Tables:\n{raw_tables_only}\n\n"
            f"Write one BigQuery SQL SELECT query to answer: {question}\n"
            'Return JSON: {"sql": "..."}'
        )

        def _call_sql() -> Any:
            client = self._clients.genai(location=spec.location)
            cfg = types.GenerateContentConfig(
                temperature=0.2,
                max_output_tokens=2048,
                thinking_config=_thinking_config_for(synthesis_model, effort="LOW"),
                labels=labels,
            )
            return client.models.generate_content(
                model=synthesis_model,
                contents=prompt,
                config=cfg,
            )

        resp = await run_blocking(_call_sql)
        usage = getattr(resp, "usage_metadata", None)
        in_tok = int(getattr(usage, "prompt_token_count", 0) or 0)
        out_tok = int(getattr(usage, "candidates_token_count", 0) or 0)
        parsed = _extract_json_obj(resp.text or "")
        sql = str(parsed.get("sql", "")).strip()
        await em.complete(h1, detail=f"Generated single-shot SQL ({len(sql)} chars)", sql_preview=sql)

        h2 = await em.start(
            "baseline_bq_exec",
            "Single-Shot BigQuery Execution (No Critic Self-Correction)",
            service="BigQuery",
            agent_node="bq_execute",
            iteration=1,
        )

        rows: list[dict[str, Any]] = []
        telemetry: SQLTelemetry | None = None
        exec_error = ""
        extra_ds = {dataset_override} if dataset_override else None
        try:
            rows, telemetry = await self._bq_runner.execute_readonly(
                sql,
                extra_datasets=extra_ds,
                max_rows=100,
                use_query_cache=False,
                component="single_shot_query",
            )
            await em.complete(
                h2,
                row_count=telemetry.row_count,
                bytes_processed=telemetry.dry_run_bytes_processed,
                cache_hit=telemetry.cache_hit,
                detail=f"{telemetry.row_count} rows · cache_hit={telemetry.cache_hit}",
                sql_preview=telemetry.sql,
            )
        except (SQLPolicyViolationError, Exception) as exc:
            exec_error = str(exc)
            await em.fail(h2, error=exec_error)

        narrative = ""
        findings: list[str] = []
        if rows and telemetry:
            h3 = await em.start(
                "baseline_narrative",
                "Single-Shot Summary",
                service=f"Vertex AI ({synthesis_model})",
                agent_node="narrative_synthesizer",
            )
            nar_prompt = (
                f"Question: {question}\nRows: {json.dumps(rows[:20], default=str)}\n"
                'Summarize briefly in JSON: {"narrative": "...", "key_findings": ["..."]}'
            )

            def _call_nar() -> Any:
                client = self._clients.genai(location=spec.location)
                cfg = types.GenerateContentConfig(
                    temperature=0.2,
                    max_output_tokens=1536,
                    thinking_config=_thinking_config_for(synthesis_model, effort="LOW"),
                    labels=labels,
                )
                return client.models.generate_content(
                    model=synthesis_model,
                    contents=nar_prompt,
                    config=cfg,
                )

            n_resp = await run_blocking(_call_nar)
            n_usage = getattr(n_resp, "usage_metadata", None)
            in_tok += int(getattr(n_usage, "prompt_token_count", 0) or 0)
            out_tok += int(getattr(n_usage, "candidates_token_count", 0) or 0)
            np = _extract_json_obj(n_resp.text or "")
            narrative = str(np.get("narrative") or (n_resp.text or "")).strip()
            findings = [str(x) for x in np.get("key_findings", []) if str(x).strip()][:4]
            await em.complete(h3, detail="Generated baseline summary")

            baseline_pair: tuple[str, float] | None = None
            chk = _baseline_check_spec(pack.pack_id, telemetry.sql)
            if chk is not None:
                tname, expr, where_c, col_hint = chk
                matched_col = next(
                    (c for c in rows[0].keys() if col_hint in c.lower() or "revenue" in c.lower() or "margin" in c.lower()),
                    None,
                )
                if matched_col:
                    base_val = await self._bq_runner.fetch_fact_baseline_total(
                        tname, expr, where_clause=where_c, dataset_override=dataset_override
                    )
                    if base_val is not None:
                        baseline_pair = (matched_col, base_val)

            critique = evaluate_query_result(
                sql=telemetry.sql,
                rows=rows,
                narrative=narrative,
                baseline_fact_total=baseline_pair,
            )
        else:
            critique = CritiqueVerdict(
                passed=False,
                empty_slice=True,
                numeric_groundedness=0.0,
                diagnostics=[exec_error or "Single-shot SQL returned no executable results"],
            )
            narrative = f"Single-shot baseline failed without self-correction: {critique.diagnostics[0]}"

        total_ms = max(1, int((time.perf_counter() - t0) * 1000))
        ai_cost = estimate_llm_cost_usd(synthesis_model, in_tok, out_tok)
        bq_cost = telemetry.bq_scan_cost_usd if telemetry else 0.0

        iter_rec = LoopIterationRecord(
            iteration=1,
            status=LoopStatus.CRITIQUE_PASSED if critique.passed else LoopStatus.FAILED_SAFE,
            sql=telemetry.sql if telemetry else sql,
            dry_run_bytes=telemetry.dry_run_bytes_processed if telemetry else 0,
            cache_hit=telemetry.cache_hit if telemetry else False,
            row_count=len(rows),
            critic_passed=critique.passed,
            diagnostic_feedback="; ".join(critique.diagnostics)[:400],
            latency_ms=total_ms,
        )

        return AnalysisResult(
            run_id=run_id,
            pack_id=pack.pack_id,
            question_id=question_id,
            question=question,
            engine_id="single_shot_sql_baseline",
            synthesis_model=synthesis_model,
            mode="live",
            final_status=LoopStatus.CRITIQUE_PASSED if critique.passed else LoopStatus.FAILED_SAFE,
            iterations=[iter_rec],
            final_sql=telemetry.sql if telemetry else sql,
            sql_telemetry=telemetry,
            rows=rows[:50],
            chart_spec=_infer_chart_spec(rows, question_title or question[:80], preferred_type=preferred_chart_type),
            narrative=narrative,
            key_findings=findings,
            critique=critique,
            total_latency_ms=total_ms,
            input_tokens=in_tok,
            output_tokens=out_tok,
            engine_cost_usd=round(ai_cost + bq_cost, 6),
            recorded_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
