#!/usr/bin/env python3
"""Idempotent GCP Tier-1 Serverless Seeder for STR-10 (Vision QC Pipeline).

Provisions/updates with mandatory 6-key FinOps labels (`solution_id=str10`, `solution=vision_qc_pipeline`):
  1. Hardened GCS bucket (`<project>-str10-vision-qc-pipeline`, UBLA + PAP + 7d soft delete) + pack assets
  2. Pub/Sub topic (`str10-vision-qc-events`) via REST v1 with 6-key labels (zero extra SDK)
  3. BigQuery dataset `str10_vision_qc_pipeline` + 4 labeled tables + live `gemini-embedding-2` (3072-d)
     eCFR/SOP `spec_chunks` + 180 deterministic `shift_telemetry` rows (60 shifts x 3 packs with latest-shift spike)
     + 3 baseline `inspections` rows
  4. BQML `ARIMA_PLUS` model `defect_rate_spc_model` trained on `shift_telemetry` (labeled post-training)
  5. Named Firestore Native DB (`str10-vision-qc-pipeline`) seeded with 12 QC scenarios + 3 baseline runs
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

SOLUTION_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SOLUTION_ROOT / "backend"))

import httpx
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
from app.engines.capa_broker import seed_baseline_run_summaries
from app.engines.spc_analytics import build_seed_shift_telemetry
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


def ensure_pubsub_topic(
    clients: GCPClientPool,
    *,
    project_id: str,
    topic_name: str,
    labels: dict[str, str],
) -> None:
    headers = clients.auth_headers()
    if not headers:
        raise RuntimeError("ADC bearer token unavailable for Pub/Sub topic provisioning.")
    resource = f"projects/{project_id}/topics/{topic_name}"
    url = f"https://pubsub.googleapis.com/v1/{resource}"
    with httpx.Client(timeout=15.0) as hc:
        resp = hc.put(url, headers=headers, json={"labels": labels})
        if resp.status_code == 200:
            print(f"[Pub/Sub] Created labeled topic: {resource}")
            return
        if resp.status_code == 409:
            patch = hc.patch(
                url,
                headers=headers,
                json={"topic": {"name": resource, "labels": labels}, "updateMask": "labels"},
            )
            if patch.status_code == 200:
                print(f"[Pub/Sub] Updated labels on existing topic: {resource}")
                return
            raise RuntimeError(f"Pub/Sub label patch failed (HTTP {patch.status_code}): {patch.text[:240]}")
        raise RuntimeError(f"Pub/Sub topic create failed (HTTP {resp.status_code}): {resp.text[:240]}")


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
    ddl_sql = (
        ddl_path.read_text(encoding="utf-8")
        .replace("${PROJECT_ID}", project_id)
        .replace("${DATASET}", dataset_id)
    )
    for raw_stmt in ddl_sql.split(";"):
        lines = [ln for ln in raw_stmt.splitlines() if not ln.strip().startswith("--")]
        stmt = "\n".join(lines).strip()
        if not stmt:
            continue
        cfg = bigquery.QueryJobConfig(labels=labels)
        bq.query(stmt, job_config=cfg).result(timeout=30.0)

    for tbl_name in ("spec_chunks", "inspections", "shift_telemetry", "capa_records"):
        tbl = bq.get_table(f"{project_id}.{dataset_id}.{tbl_name}")
        tbl.labels = labels
        bq.update_table(tbl, ["labels"])
    print(f"[BigQuery] Dataset & 4 labeled tables ready: {project_id}.{dataset_id} ({bq_location})")


def train_bqml_spc_model(
    bq: bigquery.Client,
    *,
    project_id: str,
    dataset_id: str,
    model_name: str,
    labels: dict[str, str],
) -> None:
    """Train BQML ARIMA_PLUS SPC model and apply 6-key FinOps labels post-training."""
    model_fqn = f"{project_id}.{dataset_id}.{model_name}"
    tel_fqn = f"{project_id}.{dataset_id}.shift_telemetry"
    # Note: Do NOT pass labels= inside CREATE MODEL OPTIONS(...) — BQML treats that as input_label_cols.
    sql = f"""
    CREATE OR REPLACE MODEL `{model_fqn}`
    OPTIONS(
      model_type = 'ARIMA_PLUS',
      time_series_timestamp_col = 'shift_ts',
      time_series_data_col = 'defect_rate',
      time_series_id_col = 'pack_id',
      data_frequency = 'DAILY',
      auto_arima = TRUE,
      clean_spikes_and_dips = TRUE
    ) AS
    SELECT pack_id, shift_ts, defect_rate
    FROM `{tel_fqn}`
    """
    cfg = bigquery.QueryJobConfig(labels=labels)
    bq.query(sql, job_config=cfg).result(timeout=180.0)

    model_ref = bq.get_model(model_fqn)
    model_ref.labels = labels
    bq.update_model(model_ref, ["labels"])
    print(f"[BQML] Trained & labeled ARIMA_PLUS model: {model_fqn}")


def _content_type_for(path: Path) -> str:
    ext = path.suffix.lower()
    if ext == ".png":
        return "image/png"
    if ext in (".jpg", ".jpeg"):
        return "image/jpeg"
    if ext == ".webp":
        return "image/webp"
    if ext == ".json":
        return "application/json"
    if ext in (".yaml", ".yml"):
        return "application/x-yaml"
    return "text/plain"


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

    # 1. GCS Bucket + Upload pack assets (pack.yaml, MANIFEST.json, images/*.png, sources/*.txt)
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
            blob = bucket.blob(f"packs/{pack.pack_id}/{rel}")
            blob.metadata = labels
            blob.upload_from_filename(str(file_path), content_type=_content_type_for(file_path))
            uploaded += 1
    print(f"[GCS] Uploaded {uploaded} pack asset file(s) to gs://{bucket.name}/packs/")

    # 2. Pub/Sub Topic (REST v1)
    ensure_pubsub_topic(
        clients,
        project_id=project_id,
        topic_name=settings.pubsub_topic,
        labels=labels,
    )

    # 3. BigQuery Schema + Live gemini-embedding-2 (3072-d) Spec Vectors + Shift Telemetry + Baseline Runs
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
    spec_rows: list[dict[str, Any]] = []
    shift_rows: list[dict[str, Any]] = []

    for pack in registry.list_packs():
        for ch in pack.spec_chunks:
            emb_resp = genai_global.models.embed_content(
                model=DEFAULT_EMBEDDING_MODEL,
                contents=f"{ch.title}\n{ch.citation_code}\n{ch.content}",
                config=types.EmbedContentConfig(output_dimensionality=EMBEDDING_DIMENSION),
            )
            vec = [float(x) for x in emb_resp.embeddings[0].values]
            spec_rows.append(
                {
                    "chunk_id": ch.chunk_id,
                    "pack_id": ch.pack_id,
                    "citation_code": ch.citation_code,
                    "title": ch.title,
                    "source_url": ch.source_url,
                    "provenance": ch.provenance,
                    "content": ch.content,
                    "embedding": vec,
                    "updated_at": now_ts,
                }
            )
        shift_rows.extend(build_seed_shift_telemetry(pack, num_shifts=60))

    sc_table = f"{project_id}.{settings.bq_dataset}.spec_chunks"
    bq.load_table_from_json(
        spec_rows,
        sc_table,
        job_config=bigquery.LoadJobConfig(
            write_disposition=bigquery.WriteDisposition.WRITE_TRUNCATE,
            source_format=bigquery.SourceFormat.NEWLINE_DELIMITED_JSON,
            schema=bq.get_table(sc_table).schema,
            labels=labels,
        ),
    ).result(timeout=60.0)

    st_table = f"{project_id}.{settings.bq_dataset}.shift_telemetry"
    bq.load_table_from_json(
        shift_rows,
        st_table,
        job_config=bigquery.LoadJobConfig(
            write_disposition=bigquery.WriteDisposition.WRITE_TRUNCATE,
            source_format=bigquery.SourceFormat.NEWLINE_DELIMITED_JSON,
            schema=bq.get_table(st_table).schema,
            labels=labels,
        ),
    ).result(timeout=60.0)

    baseline_rows = [
        {
            "run_id": r.run_id,
            "pack_id": r.pack_id,
            "scenario_id": r.scenario_id,
            "engine_id": r.engine_id,
            "mode": "replay",
            "synthesis_model": DEFAULT_SYNTHESIS_MODEL,
            "lot_id": r.lot_id,
            "line_id": r.line_id,
            "decision_state": r.decision_state.value,
            "vision_source": "skipped_pre_gate"
            if r.decision_state.value == "IMAGE_QUALITY_REJECTED"
            else "offline_pack_ocr",
            "quality_passed": r.decision_state.value != "IMAGE_QUALITY_REJECTED",
            "brightness_mean": 12.9 if r.decision_state.value == "IMAGE_QUALITY_REJECTED" else 142.0,
            "blur_score": 1.8 if r.decision_state.value == "IMAGE_QUALITY_REJECTED" else 1540.0,
            "critical_count": r.critical_count,
            "minor_count": r.minor_count,
            "defect_codes": ["SEAL_BREACHED", "OUT_OF_STOCK", "PRICE_TAG_MISMATCH"]
            if r.scenario_id == "ret_s02"
            else [],
            "planogram_compliance_pct": 56.2 if r.scenario_id == "ret_s02" else None,
            "mean_bbox_iou": None,
            "citation_precision": r.citation_precision,
            "unsafe_override_blocked": False,
            "latency_ms": 0,
            "engine_cost_usd": 0.0,
            "vision_cost_usd": 0.0,
            "composite_score": None,
            "recorded_at": now_ts,
        }
        for r in seed_baseline_run_summaries()
    ]
    ins_table = f"{project_id}.{settings.bq_dataset}.inspections"
    bq.load_table_from_json(
        baseline_rows,
        ins_table,
        job_config=bigquery.LoadJobConfig(
            write_disposition=bigquery.WriteDisposition.WRITE_TRUNCATE,
            source_format=bigquery.SourceFormat.NEWLINE_DELIMITED_JSON,
            schema=bq.get_table(ins_table).schema,
            labels=labels,
        ),
    ).result(timeout=60.0)
    print(
        f"[BigQuery] Seeded {len(spec_rows)} eCFR/SOP vectors (3072-d), "
        f"{len(shift_rows)} shift telemetry rows, and {len(baseline_rows)} baseline inspections"
    )

    # 4. BQML ARIMA_PLUS SPC Anomaly Model
    train_bqml_spc_model(
        bq,
        project_id=project_id,
        dataset_id=settings.bq_dataset,
        model_name=settings.bqml_spc_model,
        labels=labels,
    )

    # 5. Seed Named Firestore Native DB
    fs_docs = 0
    try:
        fs = clients.firestore()
        for pack in registry.list_packs():
            for sc in pack.scenarios:
                fs.collection("qc_scenarios").document(f"{pack.pack_id}__{sc.scenario_id}").set(
                    {
                        "pack_id": pack.pack_id,
                        "scenario_id": sc.scenario_id,
                        "title": sc.title,
                        "priority": sc.priority,
                        "lot_id": sc.lot_id,
                        "line_id": sc.line_id,
                        "facility_label": pack.facility_label,
                        "expected_state": sc.expected_state.value,
                        "gcs_image_uri": f"gs://{bucket.name}/packs/{pack.pack_id}/{sc.image_asset}",
                        "gcs_pack_uri": f"gs://{bucket.name}/packs/{pack.pack_id}/pack.yaml",
                    }
                )
                fs_docs += 1
        for r in seed_baseline_run_summaries():
            fs.collection("qc_runs").document(r.run_id).set(r.model_dump())
            fs_docs += 1
        print(f"[Firestore] Seeded {fs_docs} document(s) into database '{settings.firestore_database}'")
    except Exception as exc:
        print(f"[Firestore] Warning: could not seed database '{settings.firestore_database}': {exc}")

    return {
        "bucket": bucket.name,
        "uploaded_files": uploaded,
        "pubsub_topic": settings.pubsub_topic,
        "spec_vectors": len(spec_rows),
        "shift_telemetry_rows": len(shift_rows),
        "baseline_inspections": len(baseline_rows),
        "bqml_model": settings.bqml_spc_model,
        "firestore_docs": fs_docs,
    }


if __name__ == "__main__":
    print(json.dumps(seed_all(), indent=2))
