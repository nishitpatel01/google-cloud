#!/usr/bin/env python3
"""Reproducible public dataset curator for ACC-02 (Self-Correcting Agentic Lakehouse & MLOps CT).

Curates three permissively licensed real public datasets into packs/<pack_id>/corpus/:
  1. retail_margin_demand   -> Google BigQuery Public Data: bigquery-public-data.thelook_ecommerce
  2. saas_churn_shapley_ct  -> IBM Telco Customer Churn (Apache 2.0, 7,043 records)
  3. cfo_variance_iceberg   -> SEC EDGAR XBRL Company Facts API (US Gov Public Domain)

Produces compressed Apache Parquet files (for GCS BigLake external tables), curated JSON
snapshots, and SHA-256 MANIFEST.json digests with zero private project identifiers stored.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import sys
import time
from collections import defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import httpx
import pyarrow as pa
import pyarrow.parquet as pq
from google.cloud import bigquery

SOLUTION_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SOLUTION_ROOT / "backend"))

from app.core.attribution import build_gcp_labels  # noqa: E402
from app.packs.loader import sha256_file  # noqa: E402

IBM_TELCO_URL = (
    "https://raw.githubusercontent.com/IBM/telco-customer-churn-on-icp4d/master/data/Telco-Customer-Churn.csv"
)
SEC_USER_AGENT = "GoogleCloudEnterpriseAIAccelerators/0.1 (research@example.org)"

SEC_ISSUERS: list[dict[str, str]] = [
    {"cik": "0001652044", "ticker": "GOOGL", "name": "Alphabet Inc.", "sector": "Cloud & AI Tech"},
    {"cik": "0000789019", "ticker": "MSFT", "name": "Microsoft Corp.", "sector": "Cloud & AI Tech"},
    {"cik": "0001045810", "ticker": "NVDA", "name": "NVIDIA Corp.", "sector": "Cloud & AI Tech"},
    {"cik": "0001108524", "ticker": "CRM", "name": "Salesforce Inc.", "sector": "Cloud & AI Tech"},
    {"cik": "0001018724", "ticker": "AMZN", "name": "Amazon.com Inc.", "sector": "Omnichannel Retail"},
    {"cik": "0000104169", "ticker": "WMT", "name": "Walmart Inc.", "sector": "Omnichannel Retail"},
    {"cik": "0000027419", "ticker": "TGT", "name": "Target Corp.", "sector": "Omnichannel Retail"},
    {"cik": "0000080424", "ticker": "PG", "name": "Procter & Gamble Co.", "sector": "Consumer Goods"},
]

CENTER_REGION_MAP: dict[str, str] = {
    "Chicago IL": "Midwest",
    "Memphis TN": "South",
    "Houston TX": "South",
    "Mobile AL": "South",
    "New Orleans LA": "South",
    "Charleston SC": "South",
    "Savannah GA": "South",
    "Port Authority of New York/New Jersey NY/NJ": "Northeast",
    "Philadelphia PA": "Northeast",
    "Los Angeles CA": "West",
}


def _write_json(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, indent=2, sort_keys=False) + "\n", encoding="utf-8")


def _write_manifest(
    corpus_dir: Path,
    *,
    pack_id: str,
    sources: list[dict[str, str]],
    record_counts: dict[str, int],
) -> None:
    files: dict[str, str] = {}
    for p in sorted(corpus_dir.iterdir()):
        if p.is_file() and p.name != "MANIFEST.json":
            files[p.name] = sha256_file(p)
    manifest = {
        "pack_id": pack_id,
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "sources": sources,
        "record_counts": record_counts,
        "files": files,
    }
    _write_json(corpus_dir / "MANIFEST.json", manifest)


# ----------------------------------------------------------------------------
# Pack 1: Retail Margin & Demand (bigquery-public-data.thelook_ecommerce)
# ----------------------------------------------------------------------------
def curate_retail_pack(bq_project: str) -> None:
    corpus_dir = SOLUTION_ROOT / "packs" / "retail_margin_demand" / "corpus"
    corpus_dir.mkdir(parents=True, exist_ok=True)
    client = bigquery.Client(project=bq_project)
    labels = build_gcp_labels(managed_by="dataset_curator", component="curate_retail")

    # 1. Distribution Centers (all 10 real hubs)
    dc_sql = """
    SELECT
      id AS center_id,
      name AS center_name,
      ROUND(latitude, 4) AS latitude,
      ROUND(longitude, 4) AS longitude
    FROM `bigquery-public-data.thelook_ecommerce.distribution_centers`
    ORDER BY id
    """
    dc_rows = [
        {
            "center_id": int(r["center_id"]),
            "center_name": str(r["center_name"]),
            "region": CENTER_REGION_MAP.get(str(r["center_name"]), "Midwest"),
            "latitude": float(r["latitude"]),
            "longitude": float(r["longitude"]),
            "data_origin": "REAL_PUBLIC",
        }
        for r in client.query(dc_sql, job_config=bigquery.QueryJobConfig(labels=labels)).result()
    ]
    center_region_by_id = {d["center_id"]: d["region"] for d in dc_rows}
    _write_json(corpus_dir / "distribution_centers.json", dc_rows)

    # 2. Order Items joined with Products (deterministic real public slice across recent 24 months)
    items_sql = """
    WITH bounds AS (
      SELECT MAX(DATE(created_at)) AS max_dt
      FROM `bigquery-public-data.thelook_ecommerce.order_items`
      WHERE DATE(created_at) <= CURRENT_DATE()
    ),
    scoped AS (
      SELECT
        oi.id AS order_item_id,
        oi.order_id,
        oi.product_id,
        p.distribution_center_id AS center_id,
        DATE(oi.created_at) AS order_date,
        oi.status AS order_status,
        p.category,
        COALESCE(p.brand, 'Unbranded') AS brand,
        p.department,
        p.sku,
        p.name AS product_name,
        ROUND(CAST(oi.sale_price AS FLOAT64), 2) AS sale_price_usd,
        ROUND(CAST(p.retail_price AS FLOAT64), 2) AS retail_price_usd,
        ROUND(CAST(p.cost AS FLOAT64), 2) AS unit_cost_usd
      FROM `bigquery-public-data.thelook_ecommerce.order_items` oi
      JOIN `bigquery-public-data.thelook_ecommerce.products` p
        ON oi.product_id = p.id
      CROSS JOIN bounds b
      WHERE DATE(oi.created_at) BETWEEN DATE_SUB(b.max_dt, INTERVAL 730 DAY) AND b.max_dt
        AND oi.status IN ('Complete', 'Returned', 'Cancelled')
        AND p.category IN (
          'Outerwear & Coats', 'Jeans', 'Sweaters', 'Active',
          'Tops & Tees', 'Dresses', 'Accessories', 'Swim'
        )
        AND oi.sale_price > 0
        AND p.cost > 0
    )
    SELECT *
    FROM scoped
    WHERE MOD(ABS(FARM_FINGERPRINT(CAST(order_item_id AS STRING))), 10) < 3
    ORDER BY order_date, order_item_id
    LIMIT 6500
    """
    raw_items = list(
        client.query(items_sql, job_config=bigquery.QueryJobConfig(labels=labels)).result()
    )

    order_items: list[dict[str, Any]] = []
    products_by_id: dict[int, dict[str, Any]] = {}
    weekly_buckets: dict[tuple[str, str, str], dict[str, Any]] = {}

    for r in raw_items:
        cid = int(r["center_id"])
        region = center_region_by_id.get(cid, "Midwest")
        sale_p = float(r["sale_price_usd"])
        retail_p = max(sale_p, float(r["retail_price_usd"]))
        cost_p = float(r["unit_cost_usd"])
        promo_disc = round(max(0.0, retail_p - sale_p), 2)
        margin = round(sale_p - cost_p, 2)
        odt: date = r["order_date"]
        week_start = (odt - (odt - date(2020, 1, 6)).days % 7 * (date(2020, 1, 7) - date(2020, 1, 6))).isoformat()
        status = str(r["order_status"])

        item = {
            "order_item_id": int(r["order_item_id"]),
            "order_id": int(r["order_id"]),
            "product_id": int(r["product_id"]),
            "center_id": cid,
            "order_date": odt.isoformat(),
            "order_status": status,
            "category": str(r["category"]),
            "brand": str(r["brand"]),
            "region": region,
            "sale_price_usd": sale_p,
            "retail_price_usd": retail_p,
            "unit_cost_usd": cost_p,
            "promo_discount_usd": promo_disc,
            "gross_margin_usd": margin,
            "data_origin": "REAL_PUBLIC",
        }
        order_items.append(item)

        pid = int(r["product_id"])
        if pid not in products_by_id:
            products_by_id[pid] = {
                "product_id": pid,
                "sku": str(r["sku"]),
                "product_name": str(r["product_name"] or "")[:120],
                "category": str(r["category"]),
                "brand": str(r["brand"]),
                "department": str(r["department"]),
                "unit_cost_usd": cost_p,
                "retail_price_usd": retail_p,
                "center_id": cid,
                "data_origin": "REAL_PUBLIC",
            }

        wk_key = (week_start, region, str(r["category"]))
        b = weekly_buckets.setdefault(
            wk_key,
            {
                "week_start": week_start,
                "region": region,
                "category": str(r["category"]),
                "order_ids": set(),
                "unit_count": 0,
                "returned_count": 0,
                "revenue_usd": 0.0,
                "cogs_usd": 0.0,
                "gross_margin_usd": 0.0,
                "promo_discount_usd": 0.0,
            },
        )
        b["order_ids"].add(int(r["order_id"]))
        b["unit_count"] += 1
        if status == "Returned":
            b["returned_count"] += 1
        if status == "Complete":
            b["revenue_usd"] += sale_p
            b["cogs_usd"] += cost_p
            b["gross_margin_usd"] += margin
            b["promo_discount_usd"] += promo_disc

    weekly_kpis: list[dict[str, Any]] = []
    for key in sorted(weekly_buckets.keys()):
        b = weekly_buckets[key]
        rev = round(b["revenue_usd"], 2)
        cogs = round(b["cogs_usd"], 2)
        gm = round(b["gross_margin_usd"], 2)
        gm_pct = round((gm / rev) * 100.0, 2) if rev > 0 else 0.0
        ret_pct = round((b["returned_count"] / b["unit_count"]) * 100.0, 2) if b["unit_count"] > 0 else 0.0
        weekly_kpis.append(
            {
                "week_start": b["week_start"],
                "region": b["region"],
                "category": b["category"],
                "order_count": len(b["order_ids"]),
                "unit_count": b["unit_count"],
                "revenue_usd": rev,
                "cogs_usd": cogs,
                "gross_margin_usd": gm,
                "gross_margin_pct": gm_pct,
                "promo_discount_usd": round(b["promo_discount_usd"], 2),
                "return_rate_pct": ret_pct,
                "data_origin": "REAL_PUBLIC",
            }
        )

    # Write compressed Apache Parquet (BigLake open format) with typed DATE column
    pq_rows = [
        {**item, "order_date": date.fromisoformat(item["order_date"])}
        for item in order_items
    ]
    schema = pa.schema(
        [
            ("order_item_id", pa.int64()),
            ("order_id", pa.int64()),
            ("product_id", pa.int64()),
            ("center_id", pa.int64()),
            ("order_date", pa.date32()),
            ("order_status", pa.string()),
            ("category", pa.string()),
            ("brand", pa.string()),
            ("region", pa.string()),
            ("sale_price_usd", pa.float64()),
            ("retail_price_usd", pa.float64()),
            ("unit_cost_usd", pa.float64()),
            ("promo_discount_usd", pa.float64()),
            ("gross_margin_usd", pa.float64()),
            ("data_origin", pa.string()),
        ]
    )
    table = pa.Table.from_pylist(pq_rows, schema=schema)
    pq.write_table(table, corpus_dir / "retail_order_items.parquet", compression="zstd")

    _write_json(corpus_dir / "retail_products.json", list(products_by_id.values()))
    _write_json(corpus_dir / "retail_weekly_kpis.json", weekly_kpis)
    _write_json(corpus_dir / "retail_order_items_sample.json", order_items[:120])

    _write_manifest(
        corpus_dir,
        pack_id="retail_margin_demand",
        sources=[
            {
                "name": "Google BigQuery Public Data — theLook eCommerce",
                "dataset": "bigquery-public-data.thelook_ecommerce",
                "license": "Apache License 2.0",
                "data_origin": "REAL_PUBLIC",
            }
        ],
        record_counts={
            "distribution_centers": len(dc_rows),
            "retail_products": len(products_by_id),
            "retail_order_items": len(order_items),
            "retail_weekly_kpis": len(weekly_kpis),
        },
    )
    print(
        f"[OK] retail_margin_demand: {len(order_items)} order items (Parquet), "
        f"{len(products_by_id)} products, {len(weekly_kpis)} weekly KPI slices"
    )


# ----------------------------------------------------------------------------
# Pack 2: SaaS / Telco Churn Shapley & CT (IBM Telco Customer Churn, Apache 2.0)
# ----------------------------------------------------------------------------
def curate_churn_pack() -> None:
    corpus_dir = SOLUTION_ROOT / "packs" / "saas_churn_shapley_ct" / "corpus"
    corpus_dir.mkdir(parents=True, exist_ok=True)

    resp = httpx.get(IBM_TELCO_URL, timeout=30.0, follow_redirects=True)
    resp.raise_for_status()
    reader = csv.DictReader(io.StringIO(resp.text))

    rows: list[dict[str, Any]] = []
    for raw in reader:
        cid = raw["customerID"].strip()
        tenure = int(raw["tenure"])
        monthly = round(float(raw["MonthlyCharges"]), 2)
        total_raw = raw["TotalCharges"].strip()
        total = round(float(total_raw), 2) if total_raw else round(monthly * max(1, tenure), 2)
        churned = 1 if raw["Churn"].strip().lower() == "yes" else 0
        # Deterministic 80/20 train/eval split via SHA-256
        bucket_int = int(hashlib.sha256(cid.encode("utf-8")).hexdigest()[:8], 16) % 10
        split_bucket = "eval" if bucket_int < 2 else "train"

        rows.append(
            {
                "customer_id": cid,
                "gender": raw["gender"].strip(),
                "senior_citizen": int(raw["SeniorCitizen"]),
                "partner": raw["Partner"].strip(),
                "dependents": raw["Dependents"].strip(),
                "tenure_months": tenure,
                "phone_service": raw["PhoneService"].strip(),
                "multiple_lines": raw["MultipleLines"].strip(),
                "internet_service": raw["InternetService"].strip(),
                "online_security": raw["OnlineSecurity"].strip(),
                "online_backup": raw["OnlineBackup"].strip(),
                "device_protection": raw["DeviceProtection"].strip(),
                "tech_support": raw["TechSupport"].strip(),
                "streaming_tv": raw["StreamingTV"].strip(),
                "streaming_movies": raw["StreamingMovies"].strip(),
                "contract_type": raw["Contract"].strip(),
                "paperless_billing": raw["PaperlessBilling"].strip(),
                "payment_method": raw["PaymentMethod"].strip(),
                "monthly_charges_usd": monthly,
                "total_charges_usd": total,
                "annual_arr_usd": round(monthly * 12.0, 2),
                "churned": churned,
                "split_bucket": split_bucket,
                "data_origin": "REAL_PUBLIC",
            }
        )

    schema = pa.schema(
        [
            ("customer_id", pa.string()),
            ("gender", pa.string()),
            ("senior_citizen", pa.int64()),
            ("partner", pa.string()),
            ("dependents", pa.string()),
            ("tenure_months", pa.int64()),
            ("phone_service", pa.string()),
            ("multiple_lines", pa.string()),
            ("internet_service", pa.string()),
            ("online_security", pa.string()),
            ("online_backup", pa.string()),
            ("device_protection", pa.string()),
            ("tech_support", pa.string()),
            ("streaming_tv", pa.string()),
            ("streaming_movies", pa.string()),
            ("contract_type", pa.string()),
            ("paperless_billing", pa.string()),
            ("payment_method", pa.string()),
            ("monthly_charges_usd", pa.float64()),
            ("total_charges_usd", pa.float64()),
            ("annual_arr_usd", pa.float64()),
            ("churned", pa.int64()),
            ("split_bucket", pa.string()),
            ("data_origin", pa.string()),
        ]
    )
    pq.write_table(
        pa.Table.from_pylist(rows, schema=schema),
        corpus_dir / "churn_customers.parquet",
        compression="zstd",
    )

    # Compute exact empirical baseline feature distributions for PSI/JS drift monitoring
    def _hist_numeric(values: list[float], edges: list[float], labels: list[str]) -> dict[str, Any]:
        counts = [0] * len(labels)
        for v in values:
            placed = False
            for idx in range(len(edges) - 1):
                if edges[idx] <= v < edges[idx + 1]:
                    counts[idx] += 1
                    placed = True
                    break
            if not placed:
                counts[-1] += 1
        total_n = max(1, sum(counts))
        return {
            "labels": labels,
            "bins": [round(c / total_n, 4) for c in counts],
            "counts": counts,
        }

    def _hist_categorical(values: list[str], order: list[str]) -> dict[str, Any]:
        counts = [sum(1 for v in values if v == cat) for cat in order]
        total_n = max(1, sum(counts))
        return {
            "labels": order,
            "bins": [round(c / total_n, 4) for c in counts],
            "counts": counts,
        }

    train_rows = [r for r in rows if r["split_bucket"] == "train"]
    eval_rows = [r for r in rows if r["split_bucket"] == "eval"]

    baseline_stats = {
        "total_accounts": len(rows),
        "train_accounts": len(train_rows),
        "eval_accounts": len(eval_rows),
        "overall_churn_rate_pct": round(sum(r["churned"] for r in rows) / len(rows) * 100.0, 2),
        "total_annual_arr_usd": round(sum(r["annual_arr_usd"] for r in rows), 2),
        "monitored_features": {
            "monthly_charges_usd": {
                **_hist_numeric(
                    [r["monthly_charges_usd"] for r in train_rows],
                    [0, 35, 60, 80, 100, 200],
                    ["<$35", "$35-$60", "$60-$80", "$80-$100", "$100+"],
                ),
                "drift_direction": "right",
            },
            "tenure_months": {
                **_hist_numeric(
                    [float(r["tenure_months"]) for r in train_rows],
                    [0, 6, 12, 24, 48, 120],
                    ["0-5m", "6-11m", "12-23m", "24-47m", "48m+"],
                ),
                "drift_direction": "left",
            },
            "contract_type": {
                **_hist_categorical(
                    [r["contract_type"] for r in train_rows],
                    ["Two year", "One year", "Month-to-month"],
                ),
                "drift_direction": "right",
            },
            "internet_service": {
                **_hist_categorical(
                    [r["internet_service"] for r in train_rows],
                    ["No", "DSL", "Fiber optic"],
                ),
                "drift_direction": "right",
            },
            "tech_support": {
                **_hist_categorical(
                    [r["tech_support"] for r in train_rows],
                    ["No internet service", "Yes", "No"],
                ),
                "drift_direction": "right",
            },
        },
    }
    _write_json(corpus_dir / "churn_baseline_stats.json", baseline_stats)

    # Top 60 high-ARR eval accounts (preserving real attributes for offline zero-cred preview)
    eval_sorted = sorted(
        eval_rows, key=lambda r: (r["churned"], r["monthly_charges_usd"]), reverse=True
    )
    _write_json(corpus_dir / "churn_eval_sample.json", eval_sorted[:60])

    _write_manifest(
        corpus_dir,
        pack_id="saas_churn_shapley_ct",
        sources=[
            {
                "name": "IBM Telco Customer Churn Sample Dataset",
                "url": IBM_TELCO_URL,
                "license": "Apache License 2.0",
                "data_origin": "REAL_PUBLIC",
            }
        ],
        record_counts={
            "churn_customers": len(rows),
            "train_split": len(train_rows),
            "eval_split": len(eval_rows),
        },
    )
    print(
        f"[OK] saas_churn_shapley_ct: {len(rows)} real accounts "
        f"(churn={baseline_stats['overall_churn_rate_pct']}%)"
    )


# ----------------------------------------------------------------------------
# Pack 3: CFO P&L Variance & BigLake Parquet (SEC EDGAR XBRL, US Gov Public Domain)
# ----------------------------------------------------------------------------
def _extract_quarterly_series(
    us_gaap: dict[str, Any], candidate_tags: list[str]
) -> dict[str, tuple[float, str, int, str]]:
    """Extract deduplicated single-quarter USD values keyed by period end date."""
    best: dict[str, tuple[str, float, int, str]] = {}
    for tag in candidate_tags:
        node = us_gaap.get(tag)
        if not node:
            continue
        usd_entries = node.get("units", {}).get("USD", [])
        for entry in usd_entries:
            form = str(entry.get("form", ""))
            if form not in {"10-Q", "10-K"}:
                continue
            start_s = entry.get("start")
            end_s = entry.get("end")
            val = entry.get("val")
            filed = str(entry.get("filed", ""))
            if not start_s or not end_s or val is None:
                continue
            try:
                d_start = date.fromisoformat(start_s)
                d_end = date.fromisoformat(end_s)
            except ValueError:
                continue
            days = (d_end - d_start).days
            if not (70 <= days <= 115):
                continue
            if d_end.year < 2022:
                continue
            fy = int(entry.get("fy") or d_end.year)
            fp = str(entry.get("fp") or f"Q{((d_end.month - 1) // 3) + 1}")
            if fp == "FY":
                fp = "Q4"
            prev = best.get(end_s)
            if prev is None or filed > prev[0]:
                best[end_s] = (filed, float(val), fy, fp)
        if len(best) >= 8:
            break
    return {end_s: (v, filed, fy, fp) for end_s, (filed, v, fy, fp) in best.items()}


def curate_cfo_edgar_pack() -> None:
    corpus_dir = SOLUTION_ROOT / "packs" / "cfo_variance_iceberg" / "corpus"
    corpus_dir.mkdir(parents=True, exist_ok=True)

    rev_tags = [
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "Revenues",
        "SalesRevenueNet",
        "RevenueFromContractWithCustomerIncludingAssessedTax",
    ]
    cogs_tags = [
        "CostOfGoodsAndServicesSold",
        "CostOfRevenue",
        "CostOfGoodsAndServiceExcludingDepreciationDepletionAndAmortization",
        "CostOfSales",
    ]
    gp_tags = ["GrossProfit"]
    opinc_tags = ["OperatingIncomeLoss"]

    all_rows: list[dict[str, Any]] = []
    headers = {"User-Agent": SEC_USER_AGENT, "Accept": "application/json"}

    with httpx.Client(headers=headers, timeout=30.0) as client:
        for issuer in SEC_ISSUERS:
            url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{issuer['cik']}.json"
            resp = client.get(url)
            resp.raise_for_status()
            us_gaap = resp.json().get("facts", {}).get("us-gaap", {})

            rev_map = _extract_quarterly_series(us_gaap, rev_tags)
            cogs_map = _extract_quarterly_series(us_gaap, cogs_tags)
            gp_map = _extract_quarterly_series(us_gaap, gp_tags)
            op_map = _extract_quarterly_series(us_gaap, opinc_tags)

            common_ends = sorted(set(rev_map.keys()) & set(op_map.keys()))
            issuer_quarters: list[dict[str, Any]] = []
            for end_s in common_ends:
                rev_val, _, _, _ = rev_map[end_s]
                op_val, _, _, _ = op_map[end_s]
                if rev_val <= 0:
                    continue
                if end_s in cogs_map:
                    cogs_val = cogs_map[end_s][0]
                    gp_val = gp_map[end_s][0] if end_s in gp_map else (rev_val - cogs_val)
                elif end_s in gp_map:
                    gp_val = gp_map[end_s][0]
                    cogs_val = max(0.0, rev_val - gp_val)
                else:
                    continue

                d_end = date.fromisoformat(end_s)
                cal_q = f"Q{((d_end.month - 1) // 3) + 1}"
                rev_m = round(rev_val / 1e6, 2)
                cogs_m = round(cogs_val / 1e6, 2)
                gp_m = round(gp_val / 1e6, 2)
                op_m = round(op_val / 1e6, 2)
                opex_m = round(max(0.0, gp_m - op_m), 2)
                gm_pct = round((gp_m / rev_m) * 100.0, 2) if rev_m > 0 else 0.0
                om_pct = round((op_m / rev_m) * 100.0, 2) if rev_m > 0 else 0.0

                issuer_quarters.append(
                    {
                        "filing_key": f"{issuer['ticker']}_{d_end.year}_{cal_q}_{end_s}",
                        "cik": issuer["cik"],
                        "ticker": issuer["ticker"],
                        "company_name": issuer["name"],
                        "sector": issuer["sector"],
                        "fiscal_year": d_end.year,
                        "fiscal_quarter": cal_q,
                        "period_end": end_s,
                        "revenue_usd_m": rev_m,
                        "cogs_usd_m": cogs_m,
                        "gross_profit_usd_m": gp_m,
                        "operating_expense_usd_m": opex_m,
                        "operating_income_usd_m": op_m,
                        "gross_margin_pct": gm_pct,
                        "operating_margin_pct": om_pct,
                    }
                )

            # Build deterministic YoY operating plan bridge (prior-year same quarter * 1.07)
            by_yq = {(r["fiscal_year"], r["fiscal_quarter"]): r for r in issuer_quarters}
            for r in issuer_quarters:
                prior = by_yq.get((r["fiscal_year"] - 1, r["fiscal_quarter"]))
                if prior:
                    plan_rev = round(prior["revenue_usd_m"] * 1.07, 2)
                    plan_op = round(prior["operating_income_usd_m"] * 1.08, 2)
                else:
                    plan_rev = round(r["revenue_usd_m"] * 0.98, 2)
                    plan_op = round(r["operating_income_usd_m"] * 0.97, 2)
                r["plan_revenue_usd_m"] = plan_rev
                r["plan_operating_income_usd_m"] = plan_op
                r["revenue_variance_usd_m"] = round(r["revenue_usd_m"] - plan_rev, 2)
                r["operating_income_variance_usd_m"] = round(r["operating_income_usd_m"] - plan_op, 2)
                r["data_origin"] = "REAL_PUBLIC_WITH_PLAN_BRIDGE"
                all_rows.append(r)

            time.sleep(0.18)

    all_rows.sort(key=lambda r: (r["ticker"], r["period_end"]))

    pq_rows = [{**r, "period_end": date.fromisoformat(r["period_end"])} for r in all_rows]
    schema = pa.schema(
        [
            ("filing_key", pa.string()),
            ("cik", pa.string()),
            ("ticker", pa.string()),
            ("company_name", pa.string()),
            ("sector", pa.string()),
            ("fiscal_year", pa.int64()),
            ("fiscal_quarter", pa.string()),
            ("period_end", pa.date32()),
            ("revenue_usd_m", pa.float64()),
            ("cogs_usd_m", pa.float64()),
            ("gross_profit_usd_m", pa.float64()),
            ("operating_expense_usd_m", pa.float64()),
            ("operating_income_usd_m", pa.float64()),
            ("gross_margin_pct", pa.float64()),
            ("operating_margin_pct", pa.float64()),
            ("plan_revenue_usd_m", pa.float64()),
            ("plan_operating_income_usd_m", pa.float64()),
            ("revenue_variance_usd_m", pa.float64()),
            ("operating_income_variance_usd_m", pa.float64()),
            ("data_origin", pa.string()),
        ]
    )
    pq.write_table(
        pa.Table.from_pylist(pq_rows, schema=schema),
        corpus_dir / "cfo_quarterly_variance.parquet",
        compression="zstd",
    )
    _write_json(corpus_dir / "cfo_quarterly_variance.json", all_rows)

    by_ticker = defaultdict(int)
    for r in all_rows:
        by_ticker[r["ticker"]] += 1

    _write_manifest(
        corpus_dir,
        pack_id="cfo_variance_iceberg",
        sources=[
            {
                "name": "SEC EDGAR XBRL Company Facts API",
                "url": "https://data.sec.gov/api/xbrl/companyfacts/",
                "license": "U.S. Government Works — Public Domain",
                "data_origin": "REAL_PUBLIC_WITH_PLAN_BRIDGE",
            }
        ],
        record_counts={"cfo_quarterly_variance": len(all_rows), "issuers": len(by_ticker)},
    )
    print(f"[OK] cfo_variance_iceberg: {len(all_rows)} real SEC quarterly filings across {dict(by_ticker)}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Curate real public datasets for ACC-02.")
    parser.add_argument(
        "--bq-project",
        default=os.environ.get("GCP_PROJECT_ID", ""),
        help="GCP project ID used only for billing the public BigQuery read (never stored).",
    )
    args = parser.parse_args()
    if not args.bq_project:
        raise SystemExit("Pass --bq-project <project_id> or set GCP_PROJECT_ID to query bigquery-public-data.")

    curate_retail_pack(args.bq_project)
    curate_churn_pack()
    curate_cfo_edgar_pack()
    print("All 3 ACC-02 public dataset packs curated with SHA-256 MANIFEST.json digests.")


if __name__ == "__main__":
    main()
