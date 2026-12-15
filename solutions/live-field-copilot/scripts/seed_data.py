#!/usr/bin/env python3
"""Idempotent GCP Tier-1 Serverless Seeder for STR-06 (GCS, BigQuery 3072-d Vectors, Firestore Native DB).

Provisions/updates with mandatory 6-key FinOps labels (`solution_id=str06`, `solution=live_field_copilot`):
  1. Hardened GCS bucket (`<project>-str06-live-field-copilot`, UBLA + PAP + 7d soft delete) + 15 camera frames
  2. BigQuery dataset `str06_live_field_copilot` + 4 tables + 10 live `gemini-embedding-2` (3072-d) OSHA/EPA/OEM rows + equipment assets + 3 baseline safety incidents
  3. Named Firestore Native DB (`str06-live-field-copilot`) seeded with 12 work-order scenarios + 3 baseline safety incidents
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

SOLUTION_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SOLUTION_ROOT / "backend"))

from google.api_core.exceptions import NotFound
from google.cloud import bigquery, storage
from google.genai import types

from app.core.attribution import build_gcp_labels, default_gcs_bucket_name
from app.core.config import DEFAULT_EMBEDDING_MODEL, EMBEDDING_DIMENSION, Settings
from app.core.gcp_clients import GCPClientPool
from app.core.models import utc_now_iso
from app.engines.ehs_broker import seed_baseline_incidents
from app.packs.loader import PackRegistry


def ensure_gcs_bucket(
    gcs: storage.Client,
    *,
    bucket_name: str,
    location: str,
    labels: dict[str, str],
) -> storage.Bucket:
    try:
        bucket = gcs.get_bucket(bucket_name)
    except NotFound:
        bucket = gcs.bucket(bucket_name)
        bucket.storage_class = "STANDARD"
        bucket = gcs.create_bucket(bucket, location=location)

    bucket.iam_configuration.uniform_bucket_level_access_enabled = True
    bucket.iam_configuration.public_access_prevention = "enforced"
    bucket.soft_delete_policy.retention_duration_seconds = 7 * 24 * 3600
    bucket.labels = labels
    bucket.patch()
    print(f"[GCS] Ready: gs://{bucket.name} (UBLA=on, PAP=enforced, soft_delete=7d)")
    return bucket


def ensure_bigquery_schema(
    bq: bigquery.Client,
    *,
    project_id: str,
    dataset_id: str,
    bq_location: str,
    labels: dict[str, str],
) -> None:
    ds_ref = bigquery.Dataset(f"{project_id}.{dataset_id}")
    ds_ref.location = bq_location
    ds_ref.labels = labels
    try:
        existing = bq.get_dataset(ds_ref)
        existing.labels = labels
        bq.update_dataset(existing, ["labels"])
    except NotFound:
        bq.create_dataset(ds_ref)

    ddl_path = SOLUTION_ROOT / "infra" / "sql" / "bigquery_schema.sql"
    ddl_sql = ddl_path.read_text(encoding="utf-8").format(project_id=project_id, dataset_id=dataset_id)
    for stmt in [s.strip() for s in ddl_sql.split(";") if s.strip()]:
        cfg = bigquery.QueryJobConfig(labels=labels)
        bq.query(stmt, job_config=cfg).result(timeout=30.0)

    for tbl_name in ("manual_chunks", "equipment_assets", "inspection_runs", "safety_incidents"):
        tbl = bq.get_table(f"{project_id}.{dataset_id}.{tbl_name}")
        tbl.labels = labels
        bq.update_table(tbl, ["labels"])
    print(f"[BigQuery] Dataset & 4 labeled tables ready: {project_id}.{dataset_id} ({bq_location})")


def seed_all() -> dict[str, Any]:
    settings = Settings()
    if not settings.gcp_project_id.strip():
        raise SystemExit("ERROR: Set GCP_PROJECT_ID in environment or .env before running seed_data.py.")

    project_id = settings.gcp_project_id.strip()
    labels = build_gcp_labels(
        tier=settings.gcp_tier,
        managed_by="seed_script",
        env=settings.gcp_env,
        component="seed_data",
    )
    registry = PackRegistry(settings.packs_dir)
    clients = GCPClientPool(settings)

    # 1. GCS Bucket + Upload 15 visual field camera frames
    gcs = clients.storage()
    bucket_name = settings.gcs_bucket.strip() or default_gcs_bucket_name(project_id)
    bucket = ensure_gcs_bucket(gcs, bucket_name=bucket_name, location=settings.bq_location, labels=labels)
    uploaded = 0
    for pack in registry.list_packs():
        assets_dir = settings.packs_dir / pack.pack_id / "assets"
        for asset in sorted(assets_dir.glob("*.png")):
            blob = bucket.blob(f"frames/{pack.pack_id}/{asset.name}")
            blob.metadata = labels
            blob.upload_from_filename(str(asset), content_type="image/png")
            uploaded += 1
    print(f"[GCS] Uploaded {uploaded} camera inspection frames to gs://{bucket.name}/frames/")

    # 2. BigQuery Schema + Live gemini-embedding-2 (3072-d) Manual Vectors + Assets + Baseline Incidents
    bq = clients.bigquery()
    ensure_bigquery_schema(
        bq,
        project_id=project_id,
        dataset_id=settings.bq_dataset,
        bq_location=settings.bq_location,
        labels=labels,
    )

    genai_global = clients.genai(location="global")
    now_ts = utc_now_iso()
    manual_rows: list[dict[str, Any]] = []
    asset_rows: list[dict[str, Any]] = []

    for pack in registry.list_packs():
        for ch in pack.manual_chunks:
            emb_resp = genai_global.models.embed_content(
                model=DEFAULT_EMBEDDING_MODEL,
                contents=f"{ch.title}\n{ch.citation_code}\n{ch.content}",
                config=types.EmbedContentConfig(output_dimensionality=EMBEDDING_DIMENSION),
            )
            vec = [float(x) for x in emb_resp.embeddings[0].values]
            manual_rows.append(
                {
                    "chunk_id": ch.chunk_id,
                    "pack_id": ch.pack_id,
                    "title": ch.title,
                    "citation_code": ch.citation_code,
                    "source_name": ch.source_name,
                    "source_url": ch.source_url,
                    "provenance": ch.provenance,
                    "content": ch.content,
                    "embedding": vec,
                    "updated_at": now_ts,
                }
            )
        for asset in pack.equipment_assets:
            asset_rows.append(asset.model_dump())

    mc_table = f"{project_id}.{settings.bq_dataset}.manual_chunks"
    bq.load_table_from_json(
        manual_rows,
        mc_table,
        job_config=bigquery.LoadJobConfig(
            write_disposition=bigquery.WriteDisposition.WRITE_TRUNCATE,
            source_format=bigquery.SourceFormat.NEWLINE_DELIMITED_JSON,
            schema=bq.get_table(mc_table).schema,
            labels=labels,
        ),
    ).result(timeout=60.0)

    ea_table = f"{project_id}.{settings.bq_dataset}.equipment_assets"
    bq.load_table_from_json(
        asset_rows,
        ea_table,
        job_config=bigquery.LoadJobConfig(
            write_disposition=bigquery.WriteDisposition.WRITE_TRUNCATE,
            source_format=bigquery.SourceFormat.NEWLINE_DELIMITED_JSON,
            schema=bq.get_table(ea_table).schema,
            labels=labels,
        ),
    ).result(timeout=60.0)

    baseline_incidents = [inc.model_dump() for inc in seed_baseline_incidents()]
    si_table = f"{project_id}.{settings.bq_dataset}.safety_incidents"
    bq.load_table_from_json(
        baseline_incidents,
        si_table,
        job_config=bigquery.LoadJobConfig(
            write_disposition=bigquery.WriteDisposition.WRITE_TRUNCATE,
            source_format=bigquery.SourceFormat.NEWLINE_DELIMITED_JSON,
            schema=bq.get_table(si_table).schema,
            labels=labels,
        ),
    ).result(timeout=60.0)
    print(
        f"[BigQuery] Seeded {len(manual_rows)} OSHA/EPA/OEM manual vectors (3072-d), "
        f"{len(asset_rows)} equipment assets, {len(baseline_incidents)} baseline safety incidents"
    )

    # 3. Seed Named Firestore Native DB
    fs_docs = 0
    try:
        fs = clients.firestore()
        for pack in registry.list_packs():
            for sc in pack.scenarios:
                fs.collection("work_orders").document(f"{pack.pack_id}__{sc.scenario_id}").set(
                    {
                        "pack_id": pack.pack_id,
                        "scenario_id": sc.scenario_id,
                        "work_order_id": sc.work_order_id,
                        "title": sc.title,
                        "priority": sc.priority,
                        "expected_state": sc.expected_state.value,
                        "gcs_frame_uri": f"gs://{bucket.name}/frames/{pack.pack_id}/{sc.frame_asset}",
                    }
                )
                fs_docs += 1
        for inc in seed_baseline_incidents():
            fs.collection("safety_incidents").document(inc.incident_id).set(inc.model_dump())
            fs_docs += 1
        print(f"[Firestore] Seeded {fs_docs} documents into database '{settings.firestore_database}'")
    except Exception as exc:
        print(f"[Firestore] Warning: could not seed database '{settings.firestore_database}': {exc}")

    return {
        "bucket": bucket.name,
        "uploaded_frames": uploaded,
        "manual_vectors": len(manual_rows),
        "equipment_assets": len(asset_rows),
        "safety_incidents": len(baseline_incidents),
        "firestore_docs": fs_docs,
    }


if __name__ == "__main__":
    print(json.dumps(seed_all(), indent=2))
