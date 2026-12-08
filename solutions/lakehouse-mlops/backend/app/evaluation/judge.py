"""Independent Evaluation Judges: Vertex AI GenAI Eval (:evaluateInstances), Claude Opus 5.5, Gemini 4/2.5.

Enforces judge_model != synthesis_model and transparent split Engine $ vs. Judge $ accounting.
"""

from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import httpx
from google.genai import types

from app.core.config import MODEL_CATALOG, Settings, validate_model_pair
from app.core.gcp_clients import GCPClientPool, run_blocking
from app.core.models import AnalysisResult, JudgeScores
from app.core.pricing import estimate_llm_cost_usd
from app.engines.adk_analyst_loop import _extract_json_obj, _thinking_config_for
from app.engines.replay import scrub_identifiers

MAX_EVIDENCE_CHARS = 24_000


def _get_adc_token() -> str:
    import google.auth
    from google.auth.transport.requests import Request as AuthRequest

    creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    if not creds.valid:
        creds.refresh(AuthRequest())
    if not creds.token:
        raise RuntimeError("Unable to obtain ADC OAuth2 token for Vertex AI evaluation")
    return str(creds.token)


def _normalize_five_point(raw: float) -> float:
    return round((max(1.0, min(5.0, float(raw))) - 1.0) / 4.0, 4)


def _build_eval_context(result: AnalysisResult, reference_notes: str = "") -> str:
    parts = [
        f"PACK_ID: {result.pack_id} | QUESTION_ID: {result.question_id}",
        f"BUSINESS_QUESTION: {result.question}",
        f"ENGINE: {result.engine_id} | FINAL_STATUS: {result.final_status.value} | ITERATIONS: {len(result.iterations)}",
        f"SQL_EXECUTED:\n{result.final_sql}",
        f"CRITIQUE_VERDICT: {result.critique.model_dump() if result.critique else {}}",
        f"RETURNED_ROWS_SAMPLE ({len(result.rows)} rows):\n{json.dumps(result.rows[:15], default=str)}",
    ]
    if reference_notes:
        parts.append(f"REFERENCE_RUBRIC: {reference_notes}")
    return "\n".join(parts)[:MAX_EVIDENCE_CHARS]


def _evaluate_vertex_genai_sync(
    *,
    settings: Settings,
    result: AnalysisResult,
    context_text: str,
) -> JudgeScores:
    t0 = time.perf_counter()
    loc = settings.gcp_region or "us-central1"
    project = settings.gcp_project_id.strip()
    if not project:
        raise RuntimeError("GCP_PROJECT_ID required for Vertex AI GenAI Evaluation")

    autorater = "gemini-2.5-pro" if result.synthesis_model != "gemini-2.5-pro" else "gemini-2.5-flash"
    autorater_uri = f"projects/{project}/locations/{loc}/publishers/google/models/{autorater}"
    url = f"https://{loc}-aiplatform.googleapis.com/v1/projects/{project}/locations/{loc}:evaluateInstances"
    headers = {"Authorization": f"Bearer {_get_adc_token()}", "Content-Type": "application/json"}

    metric_specs = {
        "sql_correctness": (
            "Score 1 to 5 how accurate, read-only, and free of 1:N join fan-out or syntax/logic bugs "
            "the executed BigQuery SQL is for answering the business question.\n"
            "Context:\n{context}\n\nResponse:\n{response}\n"
            "Output a numeric score from 1 (broken/wrong SQL) to 5 (exact, clean, optimal SQL)."
        ),
        "numeric_groundedness": (
            "Score 1 to 5 how strictly EVERY dollar amount, percentage, and metric cited in the executive "
            "narrative matches the returned BigQuery rows without hallucination.\n"
            "Context:\n{context}\n\nResponse:\n{response}\n"
            "Output a numeric score from 1 (hallucinated numbers) to 5 (100% grounded in SQL rows)."
        ),
        "executive_clarity": (
            "Score 1 to 5 how clear, actionable, and executive-ready the analytical brief and findings are.\n"
            "Context:\n{context}\n\nResponse:\n{response}\n"
            "Output a numeric score from 1 (unusable/failed) to 5 (crisp, decision-ready brief)."
        ),
    }
    instance_json = json.dumps({"context": context_text, "response": result.narrative}, ensure_ascii=False)

    def _score_metric(name: str, tpl: str) -> tuple[str, float, str]:
        body = {
            "pointwiseMetricInput": {
                "metricSpec": {"metricPromptTemplate": tpl},
                "instance": {"jsonInstance": instance_json},
            },
            "autoraterConfig": {"autoraterModel": autorater_uri},
        }
        with httpx.Client(timeout=45.0) as client:
            resp = client.post(url, headers=headers, json=body)
        if resp.status_code >= 400:
            raise RuntimeError(
                scrub_identifiers(
                    f"Vertex GenAI Eval ({name}) HTTP {resp.status_code}: {resp.text[:220]}",
                    project_id=project,
                )
            )
        pmr = resp.json().get("pointwiseMetricResult", {})
        return name, _normalize_five_point(float(pmr.get("score", 3.0))), str(pmr.get("explanation", ""))[:220]

    scores: dict[str, float] = {}
    notes: list[str] = []
    with ThreadPoolExecutor(max_workers=3) as pool:
        futs = [pool.submit(_score_metric, k, v) for k, v in metric_specs.items()]
        for fut in futs:
            k, sc, expl = fut.result()
            scores[k] = sc
            if expl:
                notes.append(f"{k}: {expl}")

    sql_c = scores["sql_correctness"]
    num_g = scores["numeric_groundedness"]
    exec_c = scores["executive_clarity"]
    composite = round(0.40 * sql_c + 0.40 * num_g + 0.20 * exec_c, 4)

    # Approximate autorater tokens (3 metrics) for transparent Judge $ accounting
    est_in = int(len(instance_json) / 3.8) * 3
    est_out = 450
    cost = estimate_llm_cost_usd("vertex-genai-eval", est_in, est_out)
    return JudgeScores(
        judge_model="vertex-genai-eval",
        sql_correctness=sql_c,
        numeric_groundedness=num_g,
        executive_clarity=exec_c,
        composite_score=composite,
        rationale=" | ".join(notes)[:500],
        judge_cost_usd=cost,
        judge_latency_ms=max(1, int((time.perf_counter() - t0) * 1000)),
    )


def _evaluate_claude_opus_sync(
    *,
    settings: Settings,
    judge_model: str,
    result: AnalysisResult,
    context_text: str,
) -> JudgeScores:
    t0 = time.perf_counter()
    project = settings.gcp_project_id.strip()
    if not project:
        raise RuntimeError("GCP_PROJECT_ID required for Vertex Claude Opus 5.5 evaluation")
    url = (
        f"https://aiplatform.googleapis.com/v1/projects/{project}/locations/global/"
        f"publishers/anthropic/models/{judge_model}:rawPredict"
    )
    prompt = (
        "You are an independent data-engineering & analytics auditor.\n"
        "Evaluate the SQL query and executive narrative strictly against the returned BigQuery rows.\n"
        f"{context_text}\n\nEXECUTIVE NARRATIVE:\n{result.narrative}\n\n"
        'Return STRICT JSON ONLY: {"sql_correctness": 0.0-1.0, "numeric_groundedness": 0.0-1.0, '
        '"executive_clarity": 0.0-1.0, "rationale": "concise audit verdict"}'
    )
    with httpx.Client(timeout=45.0) as client:
        resp = client.post(
            url,
            headers={"Authorization": f"Bearer {_get_adc_token()}", "Content-Type": "application/json"},
            json={
                "anthropic_version": "vertex-2023-10-16",
                "max_tokens": 512,
                "temperature": 0.0,
                "messages": [{"role": "user", "content": prompt}],
            },
        )
    if resp.status_code >= 400:
        raise RuntimeError(
            scrub_identifiers(f"Claude Opus judge HTTP {resp.status_code}: {resp.text[:220]}", project_id=project)
        )
    data = resp.json()
    text = "".join(blk.get("text", "") for blk in data.get("content", []) if blk.get("type") == "text")
    parsed = _extract_json_obj(text)
    usage = data.get("usage", {})
    in_tok = int(usage.get("input_tokens", 0) or 0)
    out_tok = int(usage.get("output_tokens", 0) or 0)

    sql_c = round(max(0.0, min(1.0, float(parsed.get("sql_correctness", 0.5)))), 4)
    num_g = round(max(0.0, min(1.0, float(parsed.get("numeric_groundedness", 0.5)))), 4)
    exec_c = round(max(0.0, min(1.0, float(parsed.get("executive_clarity", 0.5)))), 4)
    return JudgeScores(
        judge_model=judge_model,
        sql_correctness=sql_c,
        numeric_groundedness=num_g,
        executive_clarity=exec_c,
        composite_score=round(0.40 * sql_c + 0.40 * num_g + 0.20 * exec_c, 4),
        rationale=str(parsed.get("rationale", ""))[:500],
        judge_cost_usd=estimate_llm_cost_usd(judge_model, in_tok, out_tok),
        judge_latency_ms=max(1, int((time.perf_counter() - t0) * 1000)),
    )


def _evaluate_gemini_sync(
    *,
    settings: Settings,
    clients: GCPClientPool,
    judge_model: str,
    result: AnalysisResult,
    context_text: str,
) -> JudgeScores:
    t0 = time.perf_counter()
    spec = MODEL_CATALOG[judge_model]
    labels = settings.gcp_labels(component="independent_judge")
    prompt = (
        "You are an independent analytics judge evaluating SQL correctness, zero-hallucinated-total "
        "numeric groundedness, and executive clarity.\n"
        f"{context_text}\n\nEXECUTIVE NARRATIVE:\n{result.narrative}\n\n"
        'Return STRICT JSON ONLY: {"sql_correctness": 0.0-1.0, "numeric_groundedness": 0.0-1.0, '
        '"executive_clarity": 0.0-1.0, "rationale": "concise audit verdict"}'
    )
    client = clients.genai(location=spec.location)
    cfg = types.GenerateContentConfig(
        temperature=0.0,
        max_output_tokens=2048,
        thinking_config=_thinking_config_for(judge_model, effort="LOW"),
        labels=labels,
    )
    resp = client.models.generate_content(model=judge_model, contents=prompt, config=cfg)
    parsed = _extract_json_obj(resp.text or "")
    usage = getattr(resp, "usage_metadata", None)
    in_tok = int(getattr(usage, "prompt_token_count", 0) or 0)
    out_tok = int(getattr(usage, "candidates_token_count", 0) or 0)

    sql_c = round(max(0.0, min(1.0, float(parsed.get("sql_correctness", 0.5)))), 4)
    num_g = round(max(0.0, min(1.0, float(parsed.get("numeric_groundedness", 0.5)))), 4)
    exec_c = round(max(0.0, min(1.0, float(parsed.get("executive_clarity", 0.5)))), 4)
    return JudgeScores(
        judge_model=judge_model,
        sql_correctness=sql_c,
        numeric_groundedness=num_g,
        executive_clarity=exec_c,
        composite_score=round(0.40 * sql_c + 0.40 * num_g + 0.20 * exec_c, 4),
        rationale=str(parsed.get("rationale", ""))[:500],
        judge_cost_usd=estimate_llm_cost_usd(judge_model, in_tok, out_tok),
        judge_latency_ms=max(1, int((time.perf_counter() - t0) * 1000)),
    )


async def evaluate_analysis_result(
    *,
    settings: Settings,
    clients: GCPClientPool,
    result: AnalysisResult,
    judge_model: str,
    reference_notes: str = "",
) -> JudgeScores:
    """Independently score an AnalysisResult while strictly enforcing judge_model != synthesis_model."""
    validate_model_pair(result.synthesis_model, judge_model)
    context_text = _build_eval_context(result, reference_notes=reference_notes)
    spec = MODEL_CATALOG[judge_model]

    if spec.provider == "vertex_eval":
        return await run_blocking(
            _evaluate_vertex_genai_sync,
            settings=settings,
            result=result,
            context_text=context_text,
        )
    if spec.provider == "vertex_anthropic":
        return await run_blocking(
            _evaluate_claude_opus_sync,
            settings=settings,
            judge_model=judge_model,
            result=result,
            context_text=context_text,
        )
    return await run_blocking(
        _evaluate_gemini_sync,
        settings=settings,
        clients=clients,
        judge_model=judge_model,
        result=result,
        context_text=context_text,
    )
