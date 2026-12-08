"""Google ADK 2.16 Self-Correcting LoopAgent (SchemaCatalog -> SQLAuthor -> StatisticalCritic)."""

from __future__ import annotations

import json
import re
import time
import uuid
from datetime import datetime, timezone
from typing import Any, AsyncGenerator

from google.adk.agents import BaseAgent, LoopAgent
from google.adk.events import Event, EventActions
from google.adk.runners import InMemoryRunner
from google.genai import types

from app.core.config import DEFAULT_SYNTHESIS_MODEL, MODEL_CATALOG, Settings
from app.core.gcp_clients import GCPClientPool, run_blocking
from app.core.models import (
    AnalysisResult,
    ChartSpec,
    CritiqueVerdict,
    LoopIterationRecord,
    LoopStatus,
    SQLTelemetry,
)
from app.core.pricing import estimate_llm_cost_usd
from app.core.sql_critic import evaluate_query_result
from app.core.stage_emitter import StageEmitter
from app.engines.safe_bq_runner import SQLPolicyViolationError, SafeBigQueryRunner
from app.engines.schema_introspector import SchemaIntrospector, SchemaSnapshot
from app.packs.loader import PackDefinition

MAX_LOOP_ITERATIONS = 3
_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)
_SQL_FENCE_RE = re.compile(r"```(?:sql)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)


def _thinking_config_for(model_id: str, *, effort: str = "LOW") -> types.ThinkingConfig:
    if model_id.startswith("gemini-4"):
        return types.ThinkingConfig(thinking_level=effort)
    return types.ThinkingConfig(thinking_budget=0)


def _extract_json_obj(text: str) -> dict[str, Any]:
    raw = (text or "").strip()
    m = _JSON_FENCE_RE.search(raw)
    candidate = m.group(1) if m else raw
    start = candidate.find("{")
    end = candidate.rfind("}")
    if start != -1 and end != -1 and end > start:
        try:
            return json.loads(candidate[start : end + 1])
        except json.JSONDecodeError:
            pass
    # Fallback: extract raw SQL fence if model returned markdown SQL
    sm = _SQL_FENCE_RE.search(raw)
    if sm:
        return {"sql": sm.group(1).strip()}
    return {}


def _infer_chart_spec(
    rows: list[dict[str, Any]],
    question_title: str,
    preferred_type: str = "bar",
    hint: dict[str, Any] | None = None,
) -> ChartSpec:
    if hint and hint.get("x_key") and hint.get("y_keys") and rows:
        keys = set(rows[0].keys())
        valid_ys = [k for k in hint["y_keys"] if k in keys]
        if hint["x_key"] in keys and valid_ys:
            ctype = hint.get("chart_type", preferred_type)
            if ctype not in {"bar", "line_forecast", "waterfall", "table"}:
                ctype = preferred_type if preferred_type in {"bar", "line_forecast", "waterfall", "table"} else "bar"
            return ChartSpec(
                chart_type=ctype,
                title=str(hint.get("title") or question_title)[:120],
                x_key=str(hint["x_key"]),
                y_keys=valid_ys[:3],
                y_unit=str(hint.get("y_unit") or "USD"),
                lower_bound_key=hint.get("lower_bound_key") if hint.get("lower_bound_key") in keys else None,
                upper_bound_key=hint.get("upper_bound_key") if hint.get("upper_bound_key") in keys else None,
                series_type_key=hint.get("series_type_key") if hint.get("series_type_key") in keys else None,
            )

    if not rows:
        return ChartSpec(chart_type="table", title=question_title, x_key="label", y_keys=[])

    sample = rows[0]
    keys = list(sample.keys())
    # Detect AI.FORECAST output schema automatically
    if "time_series_timestamp" in sample and "time_series_data" in sample:
        return ChartSpec(
            chart_type="line_forecast",
            title=question_title,
            x_key="time_series_timestamp",
            y_keys=["time_series_data"],
            y_unit="USD",
            lower_bound_key="prediction_interval_lower_bound" if "prediction_interval_lower_bound" in sample else None,
            upper_bound_key="prediction_interval_upper_bound" if "prediction_interval_upper_bound" in sample else None,
            series_type_key="time_series_type" if "time_series_type" in sample else None,
        )

    x_key = next(
        (k for k in keys if isinstance(sample[k], str) or "date" in k.lower() or "time" in k.lower()),
        keys[0],
    )
    y_keys = [
        k for k in keys if k != x_key and isinstance(sample[k], (int, float)) and not isinstance(sample[k], bool)
    ][:3]
    ctype = preferred_type if preferred_type in {"bar", "line_forecast", "waterfall", "table"} else "bar"
    if not y_keys:
        ctype = "table"
    return ChartSpec(chart_type=ctype, title=question_title, x_key=x_key, y_keys=y_keys)


def _baseline_check_spec(pack_id: str, sql: str) -> tuple[str, str, str, str] | None:
    """Return (table_name, metric_expr, where_clause, output_col_hint) for join fan-out audit."""
    low = (sql or "").lower()
    if "join" not in low:
        return None
    if pack_id == "retail_margin_demand" and ("retail_order_items" in low or "retail_pos_biglake" in low):
        if "gross_margin_usd" in low:
            return ("retail_order_items", "gross_margin_usd", "order_status = 'Complete'", "gross_margin_usd")
        return ("retail_order_items", "sale_price_usd", "order_status = 'Complete'", "revenue_usd")
    if pack_id == "cfo_variance_iceberg" and ("cfo_quarterly_variance" in low or "cfo_edgar_filings_biglake" in low):
        return ("cfo_quarterly_variance", "revenue_usd_m", "TRUE", "revenue_usd_m")
    return None


class _SQLAuthorAgent(BaseAgent):
    """ADK BaseAgent drafting or self-correcting read-only GoogleSQL inside LoopAgent."""

    model_config = {"arbitrary_types_allowed": True}
    settings: Settings
    clients: GCPClientPool
    emitter: StageEmitter
    synthesis_model: str
    schema_snapshot: SchemaSnapshot
    pack: PackDefinition
    question: str
    reference_notes: str = ""

    async def _run_async_impl(self, ctx: Any) -> AsyncGenerator[Event, None]:
        state = ctx.session.state
        iteration = int(state.get("iteration", 0)) + 1
        state["iteration"] = iteration
        diagnostic = str(state.get("last_diagnostic", "")).strip()
        prior_sql = str(state.get("current_sql", "")).strip()

        handle = await self.emitter.start(
            f"sql_author_iter_{iteration}",
            f"Iteration {iteration}: SQLAuthorAgent Drafting GoogleSQL"
            if iteration == 1
            else f"Iteration {iteration}: Self-Correcting SQL from Critic Feedback",
            service=f"Vertex AI ({self.synthesis_model})",
            agent_node="sql_author",
            iteration=iteration,
            detail=diagnostic[:180] if diagnostic else "Applying schema + metrics.yaml formulas",
        )

        spec = MODEL_CATALOG[self.synthesis_model]
        labels = self.settings.gcp_labels(component="adk_sql_author")

        system_prompt = (
            "You are SQLAuthorAgent in a Google Cloud Agentic Lakehouse.\n"
            "Write ONE strictly read-only BigQuery GoogleSQL query (SELECT or WITH only).\n"
            "Rules:\n"
            "1. Use ONLY fully-qualified backticked tables from the provided SCHEMA.\n"
            "2. Honor all formulas and anti-fan-out join rules in metrics.yaml (pre-aggregate before JOINs).\n"
            "3. Use SAFE_DIVIDE for percentages/ratios and ROUND(..., 2) for currency/percentages.\n"
            "4. For time-series forecasting requests, use BigQuery `AI.FORECAST(TABLE cte, data_col => '...', "
            "timestamp_col => '...', horizon => N, confidence_level => 0.95, output_historical_time_series => TRUE)` "
            "with a TIMESTAMP column and strictly regular aggregated dates.\n"
            "5. For key-driver requests, use `AI.KEY_DRIVERS(TABLE cte, metric_col => '...', dimension_cols => [...], "
            "interest_label_col => '...', top_k => 8)` where interest_label_col is BOOL and metric_col is numeric; "
            "convert `ARRAY_TO_STRING(drivers, ' | ') AS segment` so results are chart-ready.\n"
            "6. Prefer BigLake external Parquet tables (`retail_pos_biglake`, `cfo_edgar_filings_biglake`) when appropriate.\n"
            "7. Always LIMIT final output to <= 50 rows.\n"
            "Return STRICT JSON ONLY with keys: "
            '{"sql": "...", "chart_spec": {"chart_type": "bar|line_forecast|waterfall|table", '
            '"title": "...", "x_key": "...", "y_keys": ["..."], "y_unit": "USD|%|USD_M"}}.'
        )

        user_parts = [
            self.schema_snapshot.to_prompt_text(),
            f"\nBUSINESS QUESTION:\n{self.question}",
        ]
        if self.reference_notes:
            user_parts.append(f"\nANALYST GUIDANCE:\n{self.reference_notes}")
        if diagnostic and prior_sql:
            user_parts.append(
                f"\nPREVIOUS SQL FAILED CRITIQUE/EXECUTION:\n```sql\n{prior_sql}\n```\n"
                f"DIAGNOSTIC FEEDBACK TO FIX:\n{diagnostic}\n"
                "Fix the exact root cause and return a corrected JSON response."
            )

        def _call_llm() -> Any:
            client = self.clients.genai(location=spec.location)
            cfg = types.GenerateContentConfig(
                system_instruction=system_prompt,
                temperature=0.1,
                max_output_tokens=4096,
                thinking_config=_thinking_config_for(self.synthesis_model, effort="LOW"),
                labels=labels,
            )
            return client.models.generate_content(
                model=self.synthesis_model,
                contents="\n".join(user_parts),
                config=cfg,
            )

        try:
            resp = await run_blocking(_call_llm)
            raw_text = resp.text or ""
            usage = getattr(resp, "usage_metadata", None)
            in_tok = int(getattr(usage, "prompt_token_count", 0) or 0)
            out_tok = int(getattr(usage, "candidates_token_count", 0) or 0)
            parsed = _extract_json_obj(raw_text)
            sql = str(parsed.get("sql", "")).strip()
            await self.emitter.complete(
                handle,
                detail=f"Drafted {len(sql)} chars of GoogleSQL",
                sql_preview=sql,
            )
            yield Event(
                author=self.name,
                actions=EventActions(
                    state_delta={
                        "iteration": iteration,
                        "input_tokens": int(state.get("input_tokens", 0)) + in_tok,
                        "output_tokens": int(state.get("output_tokens", 0)) + out_tok,
                        "current_sql": sql,
                        "chart_hint": parsed.get("chart_spec") if isinstance(parsed.get("chart_spec"), dict) else {},
                    }
                ),
            )
            return
        except Exception as exc:
            await self.emitter.fail(handle, error=exc)
            yield Event(
                author=self.name,
                actions=EventActions(
                    state_delta={
                        "iteration": iteration,
                        "current_sql": "",
                        "last_diagnostic": f"LLM SQL authoring error: {exc}",
                    }
                ),
            )
            return


class _ExecuteAndCritiqueAgent(BaseAgent):
    """ADK BaseAgent running dry-run byte cap, BigQuery execution, and StatisticalCritic."""

    model_config = {"arbitrary_types_allowed": True}
    bq_runner: SafeBigQueryRunner
    emitter: StageEmitter
    pack: PackDefinition
    dataset_override: str | None = None

    async def _run_async_impl(self, ctx: Any) -> AsyncGenerator[Event, None]:
        state = ctx.session.state
        iteration = int(state.get("iteration", 1))
        sql = str(state.get("current_sql", "")).strip()
        iterations_log: list[dict[str, Any]] = list(state.get("iterations_log", []))
        t0 = time.perf_counter()

        bq_handle = await self.emitter.start(
            f"bq_exec_iter_{iteration}",
            f"Iteration {iteration}: Dry-Run Byte Cap & BigQuery Execution",
            service="BigQuery + BigLake",
            agent_node="bq_execute",
            iteration=iteration,
        )

        extra_ds = {self.dataset_override} if self.dataset_override else None
        try:
            rows, telemetry = await self.bq_runner.execute_readonly(
                sql,
                extra_datasets=extra_ds,
                max_rows=100,
                use_query_cache=False,
                component="adk_loop_query",
            )
            await self.emitter.complete(
                bq_handle,
                row_count=telemetry.row_count,
                bytes_processed=telemetry.dry_run_bytes_processed,
                cache_hit=telemetry.cache_hit,
                detail=(
                    f"{telemetry.row_count} rows · {telemetry.dry_run_bytes_processed / (1024*1024):.2f} MiB "
                    f"· cache_hit={telemetry.cache_hit}"
                ),
                sql_preview=telemetry.sql,
            )
        except (SQLPolicyViolationError, Exception) as exc:
            elapsed = max(1, int((time.perf_counter() - t0) * 1000))
            err_msg = str(exc)
            await self.emitter.fail(bq_handle, error=err_msg)
            iterations_log.append(
                LoopIterationRecord(
                    iteration=iteration,
                    status=LoopStatus.RETRY_WITH_DIAGNOSTIC if iteration < MAX_LOOP_ITERATIONS else LoopStatus.FAILED_SAFE,
                    sql=sql,
                    critic_passed=False,
                    diagnostic_feedback=err_msg[:400],
                    latency_ms=elapsed,
                ).model_dump()
            )
            yield Event(
                author=self.name,
                actions=EventActions(
                    state_delta={
                        "last_diagnostic": f"BigQuery validation/execution error: {err_msg}",
                        "iterations_log": iterations_log,
                    }
                ),
            )
            return

        # Step 2: Deterministic StatisticalCritic (anti-fan-out + empty slice)
        crit_handle = await self.emitter.start(
            f"critic_iter_{iteration}",
            f"Iteration {iteration}: StatisticalCriticAgent Verification",
            service="Deterministic Critic",
            agent_node="statistical_critic",
            iteration=iteration,
        )

        baseline_pair: tuple[str, float] | None = None
        spec = _baseline_check_spec(self.pack.pack_id, telemetry.sql)
        if spec is not None and rows:
            tname, expr, where_c, col_hint = spec
            matched_col = next(
                (c for c in rows[0].keys() if col_hint in c.lower() or "revenue" in c.lower() or "margin" in c.lower()),
                None,
            )
            if matched_col:
                base_val = await self.bq_runner.fetch_fact_baseline_total(
                    tname, expr, where_clause=where_c, dataset_override=self.dataset_override
                )
                if base_val is not None:
                    baseline_pair = (matched_col, base_val)

        verdict = evaluate_query_result(
            sql=telemetry.sql,
            rows=rows,
            baseline_fact_total=baseline_pair,
        )
        elapsed = max(1, int((time.perf_counter() - t0) * 1000))

        if verdict.passed:
            await self.emitter.complete(
                crit_handle,
                row_count=len(rows),
                detail="Passed empty-slice & anti-join-fan-out checks",
            )
            iterations_log.append(
                LoopIterationRecord(
                    iteration=iteration,
                    status=LoopStatus.CRITIQUE_PASSED,
                    sql=telemetry.sql,
                    dry_run_bytes=telemetry.dry_run_bytes_processed,
                    cache_hit=telemetry.cache_hit,
                    row_count=telemetry.row_count,
                    critic_passed=True,
                    latency_ms=elapsed,
                ).model_dump()
            )
            # Escalate with state_delta to persist verified SQL & terminate ADK LoopAgent cleanly!
            yield Event(
                author=self.name,
                actions=EventActions(
                    escalate=True,
                    state_delta={
                        "verified_rows": rows,
                        "verified_telemetry": telemetry.model_dump(),
                        "critique": verdict.model_dump(),
                        "loop_succeeded": True,
                        "iterations_log": iterations_log,
                    },
                ),
            )
            return

        diag = "; ".join(verdict.diagnostics)
        await self.emitter.complete(
            crit_handle,
            status="warning",
            row_count=len(rows),
            detail=f"Retry requested: {diag[:180]}",
        )
        iterations_log.append(
            LoopIterationRecord(
                iteration=iteration,
                status=LoopStatus.RETRY_WITH_DIAGNOSTIC if iteration < MAX_LOOP_ITERATIONS else LoopStatus.FAILED_SAFE,
                sql=telemetry.sql,
                dry_run_bytes=telemetry.dry_run_bytes_processed,
                cache_hit=telemetry.cache_hit,
                row_count=telemetry.row_count,
                critic_passed=False,
                diagnostic_feedback=diag[:400],
                latency_ms=elapsed,
            ).model_dump()
        )
        yield Event(
            author=self.name,
            actions=EventActions(
                state_delta={
                    "last_diagnostic": diag,
                    "verified_rows": rows,
                    "verified_telemetry": telemetry.model_dump(),
                    "critique": verdict.model_dump(),
                    "iterations_log": iterations_log,
                }
            ),
        )


class ADKAnalystLoopEngine:
    """Orchestrates SchemaIntrospector -> ADK LoopAgent (max 3 iters) -> Grounded Narrative."""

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

    async def _synthesize_narrative(
        self,
        *,
        question: str,
        rows: list[dict[str, Any]],
        sql: str,
        synthesis_model: str,
        emitter: StageEmitter,
    ) -> tuple[str, list[str], int, int]:
        handle = await emitter.start(
            "narrative_synth",
            "Executive Narrative & Numeric Grounding",
            service=f"Vertex AI ({synthesis_model})",
            agent_node="narrative_synthesizer",
        )
        spec = MODEL_CATALOG[synthesis_model]
        labels = self._settings.gcp_labels(component="adk_narrative_synth")
        sample_json = json.dumps(rows[:30], default=str)

        prompt = (
            f"BUSINESS QUESTION:\n{question}\n\n"
            f"VERIFIED BIGQUERY SQL:\n```sql\n{sql}\n```\n\n"
            f"EXACT QUERY RESULT ROWS ({len(rows)} total, top 30 shown):\n{sample_json}\n\n"
            "Write a crisp, executive-ready analytical summary grounded STRICTLY in the exact numbers "
            "present in the SQL result rows above. NEVER invent or extrapolate figures not in the rows.\n"
            'Return STRICT JSON: {"narrative": "2-4 sentence executive brief citing exact figures", '
            '"key_findings": ["bullet 1", "bullet 2", "bullet 3"]}.'
        )

        def _call() -> Any:
            client = self._clients.genai(location=spec.location)
            cfg = types.GenerateContentConfig(
                temperature=0.1,
                max_output_tokens=2048,
                thinking_config=_thinking_config_for(synthesis_model, effort="LOW"),
                labels=labels,
            )
            return client.models.generate_content(
                model=synthesis_model,
                contents=prompt,
                config=cfg,
            )

        resp = await run_blocking(_call)
        usage = getattr(resp, "usage_metadata", None)
        in_tok = int(getattr(usage, "prompt_token_count", 0) or 0)
        out_tok = int(getattr(usage, "candidates_token_count", 0) or 0)
        parsed = _extract_json_obj(resp.text or "")
        narrative = str(parsed.get("narrative") or (resp.text or "")).strip()
        findings = [str(x) for x in parsed.get("key_findings", []) if str(x).strip()][:5]
        await emitter.complete(handle, detail=f"Synthesized {len(findings)} grounded findings")
        return narrative, findings, in_tok, out_tok

    async def run(
        self,
        *,
        pack: PackDefinition,
        question_id: str,
        question: str,
        synthesis_model: str = DEFAULT_SYNTHESIS_MODEL,
        dataset_override: str | None = None,
        reference_notes: str = "",
        preferred_chart_type: str = "bar",
        question_title: str = "",
        emitter: StageEmitter | None = None,
    ) -> AnalysisResult:
        t0 = time.perf_counter()
        em = emitter or StageEmitter()
        run_id = f"loop-{uuid.uuid4().hex[:10]}"

        # 1. SchemaCatalogAgent introspection
        cat_handle = await em.start(
            "schema_catalog",
            "SchemaCatalogAgent: INFORMATION_SCHEMA + metrics.yaml",
            service="BigQuery Metadata",
            agent_node="schema_catalog",
        )
        schema_snap = await self._introspector.introspect(
            pack, dataset_override=dataset_override, live=True
        )
        await em.complete(
            cat_handle,
            row_count=len(schema_snap.tables),
            detail=f"Introspected {len(schema_snap.tables)} tables ({schema_snap.source})",
        )

        # 2. Google ADK 2.16 LoopAgent (bounded max_iterations=3)
        sql_agent = _SQLAuthorAgent(
            name="SQLAuthorAgent",
            settings=self._settings,
            clients=self._clients,
            emitter=em,
            synthesis_model=synthesis_model,
            schema_snapshot=schema_snap,
            pack=pack,
            question=question,
            reference_notes=reference_notes,
        )
        critic_agent = _ExecuteAndCritiqueAgent(
            name="StatisticalCriticAgent",
            bq_runner=self._bq_runner,
            emitter=em,
            pack=pack,
            dataset_override=dataset_override,
        )
        loop_agent = LoopAgent(
            name="LakehouseSelfCorrectionLoop",
            max_iterations=MAX_LOOP_ITERATIONS,
            sub_agents=[sql_agent, critic_agent],
        )

        runner = InMemoryRunner(agent=loop_agent, app_name="acc02_lakehouse_analyst")
        session = await runner.session_service.create_session(
            app_name="acc02_lakehouse_analyst",
            user_id="analyst",
            state={
                "iteration": 0,
                "iterations_log": [],
                "input_tokens": 0,
                "output_tokens": 0,
                "loop_succeeded": False,
            },
        )
        user_msg = types.Content(role="user", parts=[types.Part.from_text(text=question)])
        async for _ in runner.run_async(
            user_id="analyst", session_id=session.id, new_message=user_msg
        ):
            pass

        final_session = await runner.session_service.get_session(
            app_name="acc02_lakehouse_analyst", user_id="analyst", session_id=session.id
        )
        state = final_session.state if final_session else {}

        in_tokens = int(state.get("input_tokens", 0))
        out_tokens = int(state.get("output_tokens", 0))
        rows: list[dict[str, Any]] = list(state.get("verified_rows", []))
        raw_tel = state.get("verified_telemetry")
        telemetry = SQLTelemetry(**raw_tel) if isinstance(raw_tel, dict) else None
        iterations = [LoopIterationRecord(**item) for item in state.get("iterations_log", [])]
        succeeded = bool(state.get("loop_succeeded", False))

        narrative = ""
        findings: list[str] = []
        if rows and telemetry:
            narrative, findings, n_in, n_out = await self._synthesize_narrative(
                question=question,
                rows=rows,
                sql=telemetry.sql,
                synthesis_model=synthesis_model,
                emitter=em,
            )
            in_tokens += n_in
            out_tokens += n_out
            critique = evaluate_query_result(sql=telemetry.sql, rows=rows, narrative=narrative)
        else:
            critique = CritiqueVerdict(
                passed=False,
                empty_slice=True,
                numeric_groundedness=0.0,
                diagnostics=[str(state.get("last_diagnostic", "Loop exhausted without verified SQL"))],
            )
            narrative = f"Unable to complete verified SQL execution within {MAX_LOOP_ITERATIONS} iterations: {critique.diagnostics[0]}"

        chart_spec = _infer_chart_spec(
            rows,
            question_title or question[:80],
            preferred_type=preferred_chart_type,
            hint=state.get("chart_hint"),
        )
        total_ms = max(1, int((time.perf_counter() - t0) * 1000))
        ai_cost = estimate_llm_cost_usd(synthesis_model, in_tokens, out_tokens)
        bq_cost = telemetry.bq_scan_cost_usd if telemetry else 0.0

        return AnalysisResult(
            run_id=run_id,
            pack_id=pack.pack_id,
            question_id=question_id,
            question=question,
            engine_id="adk_self_correcting_loop",
            synthesis_model=synthesis_model,
            mode="live",
            final_status=LoopStatus.CRITIQUE_PASSED if succeeded else LoopStatus.FAILED_SAFE,
            iterations=iterations,
            final_sql=telemetry.sql if telemetry else str(state.get("current_sql", "")),
            sql_telemetry=telemetry,
            rows=rows[:50],
            chart_spec=chart_spec,
            narrative=narrative,
            key_findings=findings,
            critique=critique,
            total_latency_ms=total_ms,
            input_tokens=in_tokens,
            output_tokens=out_tokens,
            engine_cost_usd=round(ai_cost + bq_cost, 6),
            recorded_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
