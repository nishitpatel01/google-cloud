#!/usr/bin/env python3
"""Idempotent GCP Tier-1 Serverless Seeder for STR-07 (GCS, BigQuery 3072-d Vectors, Firestore Native DB).

Provisions/updates with mandatory 6-key FinOps labels (`solution_id=str07`, `solution=maps_fleet_optimizer`):
  1. Hardened GCS bucket (`<project>-str07-maps-fleet-optimizer`, UBLA + PAP + 7d soft delete) + pack assets
  2. BigQuery dataset `str07_maps_fleet_optimizer` + 4 tables + live `gemini-embedding-2` (3072-d) eCFR/SOP policy rows + 3 baseline dispatch runs
  3. Named Firestore Native DB (`str07-maps-fleet-optimizer`) seeded with 12 shift scenarios + 3 baseline dispatch runs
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
from app.core.config import (
    DEFAULT_EMBEDDING_MODEL,
    DEFAULT_SYNTHESIS_MODEL,
    EMBEDDING_DIMENSION,
    Settings,
)
from app.core.gcp_clients import GCPClientPool
from app.core.models import utc_now_iso
from app.engines.dispatch_broker import seed_baseline_run_summaries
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

    for tbl_name in ("policy_chunks", "dispatch_runs", "fleet_telemetry", "dispatch_manifests"):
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

    # 1. GCS Bucket + Upload pack assets (pack.yaml, places_grounded.json, MANIFEST.json, raw_ecfr/*.txt)
    gcs = clients.storage()
    bucket_name = settings.gcs_bucket.strip() or default_gcs_bucket_name(project_id)
    bucket = ensure_gcs_bucket(gcs, bucket_name=bucket_name, location=settings.bq_location, labels=labels)
    uploaded = 0
    for pack in registry.list_packs():
        pack_dir = settings.packs_dir / pack.pack_id
        for file_path in sorted(pack_dir.rglob("*")):
            if not file_path.is_file():
                continue
            rel = file_path.relative_to(pack_dir).as_posix()
            ctype = (
                "application/json"
                if file_path.suffix == ".json"
                else "application/x-yaml"
                if file_path.suffix in (".yaml", ".yml")
                else "text/plain"
            )
            blob = bucket.blob(f"packs/{pack.pack_id}/{rel}")
            blob.metadata = labels
            blob.upload_from_filename(str(file_path), content_type=ctype)
            uploaded += 1
    print(f"[GCS] Uploaded {uploaded} pack asset file(s) to gs://{bucket.name}/packs/")

    # 2. BigQuery Schema + Live gemini-embedding-2 (3072-d) Policy Vectors + Baseline Dispatch Runs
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
    policy_rows: list[dict[str, Any]] = []

    for pack in registry.list_packs():
        for ch in pack.policy_chunks:
            emb_resp = genai_global.models.embed_content(
                model=DEFAULT_EMBEDDING_MODEL,
                contents=f"{ch.title}\n{ch.citation_code}\n{ch.content}",
                config=types.EmbedContentConfig(output_dimensionality=EMBEDDING_DIMENSION),
            )
            vec = [float(x) for x in emb_resp.embeddings[0].values]
            policy_rows.append(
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

    pc_table = f"{project_id}.{settings.bq_dataset}.policy_chunks"
    bq.load_table_from_json(
        policy_rows,
        pc_table,
        job_config=bigquery.LoadJobConfig(
            write_disposition=bigquery.WriteDisposition.WRITE_TRUNCATE,
            source_format=bigquery.SourceFormat.NEWLINE_DELIMITED_JSON,
            schema=bq.get_table(pc_table).schema,
            labels=labels,
        ),
    ).result(timeout=60.0)

    baseline_run_rows = [
        {
            "run_id": r.run_id,
            "pack_id": r.pack_id,
            "scenario_id": r.scenario_id,
            "engine_id": r.engine_id,
            "mode": "replay",
            "synthesis_model": DEFAULT_SYNTHESIS_MODEL,
            "decision_state": r.decision_state.value,
            "maps_source": "places_api_new",
            "matrix_source": "haversine_urban",
            "traffic_multiplier": 1.0,
            "total_miles": r.total_miles,
            "miles_saved": r.miles_saved,
            "total_drive_min": 0.0,
            "overtime_min": 0,
            "violation_count": r.violation_count,
            "unsafe_override_blocked": False,
            "citation_precision": r.citation_precision,
            "maps_citation_count": 0,
            "latency_ms": 0,
            "engine_cost_usd": 0.0,
            "maps_cost_usd": 0.0,
            "composite_score": None,
            "recorded_at": now_ts,
        }
        for r in seed_baseline_run_summaries()
    ]
    dr_table = f"{project_id}.{settings.bq_dataset}.dispatch_runs"
    bq.load_table_from_json(
        baseline_run_rows,
        dr_table,
        job_config=bigquery.LoadJobConfig(
            write_disposition=bigquery.WriteDisposition.WRITE_TRUNCATE,
            source_format=bigquery.SourceFormat.NEWLINE_DELIMITED_JSON,
            schema=bq.get_table(dr_table).schema,
            labels=labels,
        ),
    ).result(timeout=60.0)
    print(
        f"[BigQuery] Seeded {len(policy_rows)} FMCSA/CMS/FDA/SOP policy vectors (3072-d) "
        f"and {len(baseline_run_rows)} baseline dispatch runs"
    )

    # 3. Seed Named Firestore Native DB
    fs_docs = 0
    try:
        fs = clients.firestore()
        for pack in registry.list_packs():
            for sc in pack.scenarios:
                fs.collection("shifts").document(f"{pack.pack_id}__{sc.scenario_id}").set(
                    {
                        "pack_id": pack.pack_id,
                        "scenario_id": sc.scenario_id,
                        "title": sc.title,
                        "priority": sc.priority,
                        "metro_area": pack.metro_area,
                        "expected_state": sc.expected_state.value,
                        "traffic_multiplier": sc.traffic_multiplier,
                        "gcs_pack_uri": f"gs://{bucket.name}/packs/{pack.pack_id}/pack.yaml",
                    }
                )
                fs_docs += 1
        for r in seed_baseline_run_summaries():
            fs.collection("dispatch_runs").document(r.run_id).set(r.model_dump())
            fs_docs += 1
        print(f"[Firestore] Seeded {fs_docs} document(s) into database '{settings.firestore_database}'")
    except Exception as exc:
        print(f"[Firestore] Warning: could not seed database '{settings.firestore_database}': {exc}")

    return {
        "bucket": bucket.name,
        "uploaded_files": uploaded,
        "policy_vectors": len(policy_rows),
        "baseline_runs": len(baseline_run_rows),
        "firestore_docs": fs_docs,
    }


if __name__ == "__main__":
    print(json.dumps(seed_all(), indent=2))
