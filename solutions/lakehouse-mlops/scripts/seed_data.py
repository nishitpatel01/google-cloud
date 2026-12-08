#!/usr/bin/env python3
"""Idempotent BigQuery, GCS BigLake Parquet, and BQML Champion model seeder for ACC-02.

Provisions & populates:
  1. Labeled GCS bucket (`{project}-acc02-lakehouse-mlops`, US) + Apache Parquet open files
  2. BigLake Cloud Resource connection (`acc02-biglake-conn`, US) + bucket-scoped objectViewer IAM
  3. Labeled BigQuery dataset (`acc02_lakehouse_mlops`, US) + 6 native tables + 2 BigLake external tables
  4. Fairness-by-design BQML `BOOSTED_TREE_CLASSIFIER` (`churn_champion_xgb`, registered to Vertex AI)
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from google.cloud import bigquery, storage

SOLUTION_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SOLUTION_ROOT / "backend"))

from app.core.attribution import (  # noqa: E402
    DEFAULT_BIGLAKE_CONNECTION,
    DEFAULT_BQ_DATASET,
    build_gcp_labels,
    default_gcs_bucket_name,
)
from app.core.drift_metrics import assert_sql_excludes_sensitive_features  # noqa: E402


def _ensure_bucket(
    storage_client: storage.Client,
    bucket_name: str,
    *,
    location: str,
    labels: dict[str, str],
) -> storage.Bucket:
    bucket = storage_client.lookup_bucket(bucket_name)
    if bucket is None:
        bucket = storage_client.bucket(bucket_name)
        bucket.iam_configuration.uniform_bucket_level_access_enabled = True
        bucket.iam_configuration.public_access_prevention = "enforced"
        bucket.labels = labels
        bucket = storage_client.create_bucket(bucket, location=location)
        print(f"[CREATED] GCS bucket gs://{bucket_name} ({location})")
    else:
        bucket.labels = labels
        bucket.patch()
        print(f"[OK]      GCS bucket gs://{bucket_name} (labels synced)")
    return bucket


def _upload_parquet_files(bucket: storage.Bucket, labels: dict[str, str]) -> None:
    uploads = [
        (
            SOLUTION_ROOT / "packs" / "retail_margin_demand" / "corpus" / "retail_order_items.parquet",
            "parquet/retail_margin_demand/retail_order_items.parquet",
        ),
        (
            SOLUTION_ROOT / "packs" / "cfo_variance_iceberg" / "corpus" / "cfo_quarterly_variance.parquet",
            "parquet/cfo_variance_iceberg/cfo_quarterly_variance.parquet",
        ),
        (
            SOLUTION_ROOT / "packs" / "saas_churn_shapley_ct" / "corpus" / "churn_customers.parquet",
            "parquet/saas_churn_shapley_ct/churn_customers.parquet",
        ),
    ]
    for local_path, blob_name in uploads:
        blob = bucket.blob(blob_name)
        blob.metadata = labels
        blob.upload_from_filename(str(local_path), content_type="application/octet-stream")
        print(f"[UPLOADED] gs://{bucket.name}/{blob_name} ({local_path.stat().st_size // 1024} KiB)")


def _ensure_biglake_connection(
    project_id: str,
    location: str,
    connection_id: str,
    bucket_name: str,
) -> str:
    """Create BigLake CLOUD_RESOURCE connection if missing and grant bucket-scoped objectViewer."""
    show_cmd = [
        "bq",
        "show",
        "--format=json",
        "--connection",
        f"--project_id={project_id}",
        f"--location={location}",
        connection_id,
    ]
    proc = subprocess.run(show_cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        mk_cmd = [
            "bq",
            "mk",
            "--connection",
            "--connection_type=CLOUD_RESOURCE",
            f"--project_id={project_id}",
            f"--location={location}",
            connection_id,
        ]
        subprocess.run(mk_cmd, check=True)
        proc = subprocess.run(show_cmd, capture_output=True, text=True, check=True)
        print(f"[CREATED] BigLake connection {project_id}.{location}.{connection_id}")
    else:
        print(f"[OK]      BigLake connection {project_id}.{location}.{connection_id}")

    conn_info = json.loads(proc.stdout)
    conn_sa = conn_info.get("cloudResource", {}).get("serviceAccountId", "")
    if conn_sa:
        subprocess.run(
            [
                "gcloud",
                "storage",
                "buckets",
                "add-iam-policy-binding",
                f"gs://{bucket_name}",
                f"--member=serviceAccount:{conn_sa}",
                "--role=roles/storage.objectViewer",
                f"--project={project_id}",
                "--quiet",
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        print(f"[IAM]     Granted objectViewer on gs://{bucket_name} to {conn_sa}")
    return conn_sa


def _load_json_table(
    bq: bigquery.Client,
    table_id: str,
    json_path: Path,
    *,
    labels: dict[str, str],
) -> int:
    rows: list[dict[str, Any]] = json.loads(json_path.read_text(encoding="utf-8"))
    cfg = bigquery.LoadJobConfig(
        source_format=bigquery.SourceFormat.NEWLINE_DELIMITED_JSON,
        write_disposition=bigquery.WriteDisposition.WRITE_TRUNCATE,
        autodetect=False,
        labels=labels,
    )
    job = bq.load_table_from_json(rows, table_id, job_config=cfg)
    job.result()
    print(f"[SEEDED]  {table_id} ({len(rows):,} rows)")
    return len(rows)


def _load_parquet_table(
    bq: bigquery.Client,
    table_id: str,
    parquet_path: Path,
    *,
    labels: dict[str, str],
) -> int:
    cfg = bigquery.LoadJobConfig(
        source_format=bigquery.SourceFormat.PARQUET,
        write_disposition=bigquery.WriteDisposition.WRITE_TRUNCATE,
        labels=labels,
    )
    with parquet_path.open("rb") as f:
        job = bq.load_table_from_file(f, table_id, job_config=cfg)
    job.result()
    tbl = bq.get_table(table_id)
    print(f"[SEEDED]  {table_id} ({tbl.num_rows:,} rows from Parquet)")
    return int(tbl.num_rows or 0)


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed BigQuery, BigLake Parquet & BQML for ACC-02.")
    parser.add_argument("--project", default=os.environ.get("GCP_PROJECT_ID", ""))
    parser.add_argument("--dataset", default=os.environ.get("BQ_DATASET", DEFAULT_BQ_DATASET))
    parser.add_argument("--location", default=os.environ.get("BQ_LOCATION", "US"))
    parser.add_argument("--bucket", default=os.environ.get("GCS_BUCKET", ""))
    parser.add_argument("--connection", default=os.environ.get("BIGLAKE_CONNECTION", DEFAULT_BIGLAKE_CONNECTION))
    parser.add_argument("--env", default=os.environ.get("GCP_ENV", "demo"))
    parser.add_argument("--tier", default=os.environ.get("GCP_TIER", "tier1_serverless"))
    parser.add_argument("--skip-ml", action="store_true", help="Skip BQML Champion model training.")
    args = parser.parse_args()

    project_id = args.project.strip()
    if not project_id:
        raise SystemExit("Pass --project <project_id> or set GCP_PROJECT_ID.")

    bucket_name = args.bucket.strip() or default_gcs_bucket_name(project_id)
    labels = build_gcp_labels(
        tier=args.tier,
        managed_by="seed_script",
        env=args.env,
        component="lakehouse_seed",
    )

    # 1. GCS bucket + Parquet open files
    storage_client = storage.Client(project=project_id)
    bucket = _ensure_bucket(storage_client, bucket_name, location=args.location, labels=labels)
    _upload_parquet_files(bucket, labels)

    # 2. BigLake Cloud Resource connection + bucket IAM
    _ensure_biglake_connection(project_id, args.location, args.connection, bucket_name)

    # 3. BigQuery schema DDL (native tables + BigLake external Parquet tables)
    bq = bigquery.Client(project=project_id, location=args.location)
    ddl_template = (SOLUTION_ROOT / "infra" / "sql" / "bigquery_schema.sql").read_text(encoding="utf-8")
    ddl_rendered = ddl_template.format(
        project_id=project_id,
        dataset_id=args.dataset,
        gcs_bucket=bucket_name,
        biglake_connection=args.connection,
        env=args.env,
        tier=args.tier,
        managed_by="seed_script",
    )
    for raw_stmt in ddl_rendered.split(";"):
        lines = [ln for ln in raw_stmt.splitlines() if not ln.strip().startswith("--")]
        stmt = "\n".join(lines).strip()
        if not stmt:
            continue
        cfg = bigquery.QueryJobConfig(labels=labels)
        bq.query(stmt, job_config=cfg).result()
    print(f"[DDL]     Applied BigQuery + BigLake external Parquet schema in {project_id}.{args.dataset}")

    # 4. Seed all 6 native tables idempotently
    fq = lambda tbl: f"{project_id}.{args.dataset}.{tbl}"
    _load_json_table(
        bq,
        fq("retail_distribution_centers"),
        SOLUTION_ROOT / "packs" / "retail_margin_demand" / "corpus" / "distribution_centers.json",
        labels=labels,
    )
    _load_json_table(
        bq,
        fq("retail_products"),
        SOLUTION_ROOT / "packs" / "retail_margin_demand" / "corpus" / "retail_products.json",
        labels=labels,
    )
    _load_parquet_table(
        bq,
        fq("retail_order_items"),
        SOLUTION_ROOT / "packs" / "retail_margin_demand" / "corpus" / "retail_order_items.parquet",
        labels=labels,
    )
    _load_json_table(
        bq,
        fq("retail_weekly_kpis"),
        SOLUTION_ROOT / "packs" / "retail_margin_demand" / "corpus" / "retail_weekly_kpis.json",
        labels=labels,
    )
    _load_parquet_table(
        bq,
        fq("churn_customers"),
        SOLUTION_ROOT / "packs" / "saas_churn_shapley_ct" / "corpus" / "churn_customers.parquet",
        labels=labels,
    )
    _load_parquet_table(
        bq,
        fq("cfo_quarterly_variance"),
        SOLUTION_ROOT / "packs" / "cfo_variance_iceberg" / "corpus" / "cfo_quarterly_variance.parquet",
        labels=labels,
    )

    # Verify both BigLake External Parquet tables return real row counts
    for ext_tbl in ("retail_pos_biglake", "cfo_edgar_filings_biglake"):
        cnt_rows = list(
            bq.query(
                f"SELECT COUNT(*) AS n FROM `{fq(ext_tbl)}`",
                job_config=bigquery.QueryJobConfig(labels=labels),
            ).result()
        )
        print(f"[BIGLAKE] {fq(ext_tbl)} -> {int(cnt_rows[0]['n']):,} Parquet rows queryable via BigLake")

    # 5. Train Fairness-by-Design BQML Champion Model registered to Vertex AI Model Registry
    if not args.skip_ml:
        train_tpl = (SOLUTION_ROOT / "infra" / "sql" / "bqml_churn_training.sql").read_text(encoding="utf-8")
        train_stmt = train_tpl.split(";")[0].strip().format(
            project_id=project_id,
            dataset_id=args.dataset,
            model_name="churn_champion_xgb",
            vertex_model_id="acc02-churn-champion",
            tier=args.tier,
            managed_by="seed_script",
            env=args.env,
        )
        violations = assert_sql_excludes_sensitive_features(train_stmt)
        if violations:
            raise RuntimeError(f"Fairness invariant violation in BQML training SQL: {violations}")
        print("[BQML]    Training churn_champion_xgb (BOOSTED_TREE_CLASSIFIER -> Vertex AI Model Registry)...")
        bq.query(train_stmt, job_config=bigquery.QueryJobConfig(labels=labels)).result()
        model_ref = bq.get_model(fq("churn_champion_xgb"))
        model_ref.labels = labels
        bq.update_model(model_ref, ["labels"])

        eval_rows = list(
            bq.query(
                f"SELECT ROUND(roc_auc, 4) AS roc_auc, ROUND(log_loss, 4) AS log_loss, ROUND(accuracy, 4) AS acc "
                f"FROM ML.EVALUATE(MODEL `{fq('churn_champion_xgb')}`)",
                job_config=bigquery.QueryJobConfig(labels=labels),
            ).result()
        )
        r = eval_rows[0]
        print(f"[BQML]    churn_champion_xgb trained: roc_auc={r['roc_auc']}, log_loss={r['log_loss']}, acc={r['acc']}")

    print("ACC-02 Argolis/GCP lakehouse seeding complete.")


if __name__ == "__main__":
    main()
