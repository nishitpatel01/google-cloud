"""BQML ML.EXPLAIN_PREDICT Shapley attribution engine & Gemini 4 CSM save-playbook drafter."""

from __future__ import annotations

import json
from typing import Any

from google.genai import types

from app.core.config import DEFAULT_SYNTHESIS_MODEL, MODEL_CATALOG, Settings
from app.core.gcp_clients import GCPClientPool, run_blocking
from app.core.models import AccountRiskPrediction, ShapleyFeatureAttribution
from app.core.pricing import estimate_llm_cost_usd
from app.engines.adk_analyst_loop import _extract_json_obj, _thinking_config_for
from app.packs.loader import PackRegistry

CHAMPION_MODEL_NAME = "churn_champion_xgb"


def _risk_tier(prob: float) -> str:
    if prob >= 0.65:
        return "HIGH"
    if prob >= 0.35:
        return "MEDIUM"
    return "LOW"


def _default_recommended_action(acct: dict[str, Any]) -> str:
    actions: list[str] = []
    if acct.get("contract_type") == "Month-to-month":
        actions.append("Offer 15% annual contract lock-in incentive")
    if acct.get("tech_support") == "No":
        actions.append("Bundle 90-day complimentary concierge Tech Support")
    if acct.get("online_security") == "No":
        actions.append("Activate included Online Security shield")
    if acct.get("payment_method") == "Electronic check":
        actions.append("Migrate to autopay with $10/mo billing credit")
    return " + ".join(actions[:2]) if actions else "Schedule proactive QBR executive check-in"


class BQMLExplainEngine:
    """Queries live BQML ML.EXPLAIN_PREDICT Shapley values and drafts tailored CSM save playbooks."""

    def __init__(
        self,
        settings: Settings,
        clients: GCPClientPool,
        packs: PackRegistry,
    ) -> None:
        self._settings = settings
        self._clients = clients
        self._packs = packs

    def _query_live_shapley_sync(self, limit: int) -> list[AccountRiskPrediction]:
        from google.cloud import bigquery

        client = self._clients.bigquery()
        project_id = self._clients.project_id
        dataset_id = self._settings.bq_dataset
        labels = self._settings.gcp_labels(component="bqml_explain_predict")

        # Fairness invariant: gender & senior_citizen are never passed to ML.EXPLAIN_PREDICT
        sql = f"""
        SELECT
          customer_id,
          contract_type,
          tenure_months,
          monthly_charges_usd,
          total_charges_usd,
          internet_service,
          tech_support,
          online_security,
          payment_method,
          annual_arr_usd,
          probability,
          baseline_prediction_value,
          top_feature_attributions
        FROM ML.EXPLAIN_PREDICT(
          MODEL `{project_id}.{dataset_id}.{CHAMPION_MODEL_NAME}`,
          (
            SELECT
              customer_id,
              contract_type,
              tenure_months,
              monthly_charges_usd,
              total_charges_usd,
              internet_service,
              online_security,
              online_backup,
              device_protection,
              tech_support,
              streaming_tv,
              streaming_movies,
              payment_method,
              paperless_billing,
              partner,
              dependents,
              phone_service,
              multiple_lines,
              annual_arr_usd
            FROM `{project_id}.{dataset_id}.churn_customers`
            WHERE split_bucket = 'eval'
          ),
          STRUCT(5 AS top_k_features)
        )
        WHERE predicted_churned = 1
        ORDER BY probability DESC, annual_arr_usd DESC
        LIMIT {int(max(1, min(limit, 50)))}
        """
        cfg = bigquery.QueryJobConfig(
            maximum_bytes_billed=self._settings.max_bytes_billed,
            labels=labels,
        )
        rows = list(client.query(sql, job_config=cfg).result())
        out: list[AccountRiskPrediction] = []
        for r in rows:
            rd = dict(r)
            prob = round(float(rd.get("probability") or 0.0), 4)
            base_val = round(float(rd.get("baseline_prediction_value") or 0.265), 4)
            attrs: list[ShapleyFeatureAttribution] = []
            for item in rd.get("top_feature_attributions") or []:
                feat = str(item.get("feature", ""))
                val = round(float(item.get("attribution") or 0.0), 4)
                attrs.append(
                    ShapleyFeatureAttribution(
                        feature=feat,
                        feature_value=str(rd.get(feat, "")),
                        attribution=val,
                        direction="increases_risk" if val >= 0 else "reduces_risk",
                    )
                )
            arr = round(float(rd.get("annual_arr_usd") or 0.0), 2)
            out.append(
                AccountRiskPrediction(
                    customer_id=str(rd["customer_id"]),
                    contract_type=str(rd["contract_type"]),
                    tenure_months=int(rd["tenure_months"]),
                    monthly_charges_usd=round(float(rd["monthly_charges_usd"]), 2),
                    total_charges_usd=round(float(rd["total_charges_usd"]), 2),
                    internet_service=str(rd["internet_service"]),
                    tech_support=str(rd["tech_support"]),
                    churn_probability=prob,
                    risk_tier=_risk_tier(prob),
                    annual_arr_at_risk_usd=round(arr * prob, 2),
                    baseline_prediction=base_val,
                    top_attributions=attrs,
                    recommended_action=_default_recommended_action(rd),
                )
            )
        return out

    def _offline_accounts(self, limit: int) -> list[AccountRiskPrediction]:
        # Prefer recorded live BQML Shapley explanations when present
        rec_path = self._settings.recordings_dir / "mlops" / "churn_explanations.json"
        if rec_path.exists():
            raw = json.loads(rec_path.read_text(encoding="utf-8"))
            return [AccountRiskPrediction(**item) for item in raw[:limit]]

        # Deterministic offline fallback from curated real IBM Telco eval sample
        sample = self._packs.load_corpus_json("saas_churn_shapley_ct", "churn_eval_sample.json")
        out: list[AccountRiskPrediction] = []
        for r in sample[:limit]:
            # Transparent additive log-odds approximation used strictly when no live recording exists
            a_contract = 0.24 if r["contract_type"] == "Month-to-month" else -0.18
            a_tenure = 0.16 if int(r["tenure_months"]) <= 12 else -0.14
            a_fiber = 0.14 if r["internet_service"] == "Fiber optic" else -0.05
            a_support = 0.11 if r["tech_support"] == "No" else -0.07
            a_pay = 0.09 if r["payment_method"] == "Electronic check" else -0.04
            prob = round(min(0.96, max(0.05, 0.265 + a_contract + a_tenure + a_fiber + a_support + a_pay)), 4)
            attrs = [
                ShapleyFeatureAttribution(
                    feature="contract_type",
                    feature_value=str(r["contract_type"]),
                    attribution=a_contract,
                    direction="increases_risk" if a_contract >= 0 else "reduces_risk",
                ),
                ShapleyFeatureAttribution(
                    feature="tenure_months",
                    feature_value=f"{r['tenure_months']} months",
                    attribution=a_tenure,
                    direction="increases_risk" if a_tenure >= 0 else "reduces_risk",
                ),
                ShapleyFeatureAttribution(
                    feature="internet_service",
                    feature_value=str(r["internet_service"]),
                    attribution=a_fiber,
                    direction="increases_risk" if a_fiber >= 0 else "reduces_risk",
                ),
                ShapleyFeatureAttribution(
                    feature="tech_support",
                    feature_value=str(r["tech_support"]),
                    attribution=a_support,
                    direction="increases_risk" if a_support >= 0 else "reduces_risk",
                ),
                ShapleyFeatureAttribution(
                    feature="payment_method",
                    feature_value=str(r["payment_method"]),
                    attribution=a_pay,
                    direction="increases_risk" if a_pay >= 0 else "reduces_risk",
                ),
            ]
            attrs.sort(key=lambda x: abs(x.attribution), reverse=True)
            arr = float(r["annual_arr_usd"])
            out.append(
                AccountRiskPrediction(
                    customer_id=str(r["customer_id"]),
                    contract_type=str(r["contract_type"]),
                    tenure_months=int(r["tenure_months"]),
                    monthly_charges_usd=round(float(r["monthly_charges_usd"]), 2),
                    total_charges_usd=round(float(r["total_charges_usd"]), 2),
                    internet_service=str(r["internet_service"]),
                    tech_support=str(r["tech_support"]),
                    churn_probability=prob,
                    risk_tier=_risk_tier(prob),
                    annual_arr_at_risk_usd=round(arr * prob, 2),
                    baseline_prediction=0.265,
                    top_attributions=attrs,
                    recommended_action=_default_recommended_action(r),
                )
            )
        out.sort(key=lambda x: (x.churn_probability, x.annual_arr_at_risk_usd), reverse=True)
        return out[:limit]

    async def list_at_risk_accounts(
        self,
        *,
        limit: int = 20,
        live: bool = False,
    ) -> tuple[list[AccountRiskPrediction], str]:
        """Return top at-risk accounts with Shapley attributions and provenance source tag."""
        if live and self._settings.live_capable:
            try:
                rows = await run_blocking(self._query_live_shapley_sync, limit)
                if rows:
                    return rows, "live_bqml_explain_predict"
            except Exception:
                pass
        rec_path = self._settings.recordings_dir / "mlops" / "churn_explanations.json"
        source = "recorded_bqml_explain_predict" if rec_path.exists() else "offline_eval_corpus"
        return self._offline_accounts(limit), source

    async def draft_csm_save_playbook(
        self,
        account: AccountRiskPrediction,
        *,
        synthesis_model: str = DEFAULT_SYNTHESIS_MODEL,
        live: bool = False,
    ) -> dict[str, Any]:
        """Draft a Shapley-grounded Customer Success save email & retention offer."""
        top_drivers = [
            f"{a.feature}={a.feature_value} ({a.attribution:+.3f})"
            for a in account.top_attributions[:4]
        ]

        if not live or not self._settings.live_capable:
            return {
                "customer_id": account.customer_id,
                "synthesis_model": synthesis_model,
                "mode": "replay",
                "subject": f"Proactive Plan Optimization & Support Upgrade for Account {account.customer_id}",
                "email_body": (
                    f"Hi Account Team ({account.customer_id}),\n\n"
                    f"Our renewal readiness review flagged that your current {account.contract_type} "
                    f"{account.internet_service} plan (${account.monthly_charges_usd:.2f}/mo, "
                    f"{account.tenure_months}m tenure) is eligible for an immediate loyalty upgrade. "
                    f"We'd like to extend: {account.recommended_action}.\n\n"
                    f"Can we spend 15 minutes this week locking in these savings before your next billing cycle?"
                ),
                "cited_shapley_drivers": top_drivers,
                "offer_summary": account.recommended_action,
                "cost_usd": 0.0,
            }

        spec = MODEL_CATALOG[synthesis_model]
        labels = self._settings.gcp_labels(component="csm_save_drafter")
        prompt = (
            f"Account ID: {account.customer_id}\n"
            f"Churn Probability: {account.churn_probability:.1%} (${account.annual_arr_at_risk_usd:.2f} ARR at risk)\n"
            f"Contract: {account.contract_type} | Tenure: {account.tenure_months}m | "
            f"Monthly: ${account.monthly_charges_usd:.2f} | Internet: {account.internet_service} | "
            f"Tech Support: {account.tech_support}\n"
            f"Top BQML ML.EXPLAIN_PREDICT Shapley Drivers: {', '.join(top_drivers)}\n"
            f"Recommended Retention Action: {account.recommended_action}\n\n"
            "Draft a concise, empathetic B2B Customer Success Manager outreach email addressing the exact "
            "Shapley drivers above (never mention 'churn score' or 'model' to the customer).\n"
            'Return STRICT JSON: {"subject": "...", "email_body": "...", "offer_summary": "..."}'
        )

        def _call() -> Any:
            client = self._clients.genai(location=spec.location)
            cfg = types.GenerateContentConfig(
                temperature=0.2,
                max_output_tokens=1536,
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
        return {
            "customer_id": account.customer_id,
            "synthesis_model": synthesis_model,
            "mode": "live",
            "subject": str(parsed.get("subject") or f"Plan Optimization for {account.customer_id}"),
            "email_body": str(parsed.get("email_body") or (resp.text or "")).strip(),
            "cited_shapley_drivers": top_drivers,
            "offer_summary": str(parsed.get("offer_summary") or account.recommended_action),
            "cost_usd": estimate_llm_cost_usd(synthesis_model, in_tok, out_tok),
        }
