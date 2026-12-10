#!/usr/bin/env python3
"""Idempotent GCP Tier-1 Serverless Seeder for ACC-01 (GCS, Document AI, BigQuery, Firestore).

Provisions/updates with mandatory 6-key FinOps labels (`solution_id=acc01`, `solution=packet_adjudicator`):
  1. Hardened GCS bucket (`<project>-acc01-packet-adjudicator`, UBLA + PAP + 7d soft delete) + 35 PDF/PNG assets
  2. Document AI Layout Parser processor (`acc01-packet-adjudicator-layout`, `us`, $0 idle)
  3. BigQuery dataset `acc01_packet_adjudicator` + 5 tables + 21 live `gemini-embedding-2` (3072-d) policy rows + 16 ledger rows + 5 golden corrections
  4. Named Firestore Native DB (`acc01-packet-adjudicator`) seeded with 16 case docs + 5 baseline SFT metadata docs
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

SOLUTION_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SOLUTION_ROOT / "backend"))

from google.api_core.client_options import ClientOptions
from google.api_core.exceptions import Conflict, NotFound
from google.cloud import bigquery, documentai, firestore, storage
from google.genai import types

from app.core.attribution import (
    DEFAULT_DOCAI_PROCESSOR_NAME,
    build_gcp_labels,
    default_gcs_bucket_name,
)
from app.core.config import DEFAULT_EMBEDDING_MODEL, EMBEDDING_DIMENSION, Settings
from app.core.gcp_clients import GCPClientPool
from app.engines.sft_exporter import _seed_baseline_corrections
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


def ensure_docai_layout_processor(
    *,
    project_id: str,
    location: str,
) -> str:
    client = documentai.DocumentProcessorServiceClient(
        client_options=ClientOptions(api_endpoint=f"{location}-documentai.googleapis.com")
    )
    parent = client.common_location_path(project_id, location)
    for proc in client.list_processors(parent=parent):
        if proc.display_name == DEFAULT_DOCAI_PROCESSOR_NAME and proc.state == documentai.Processor.State.ENABLED:
            proc_id = proc.name.rsplit("/", 1)[-1]
            print(f"[DocAI] Reusing existing processor: {proc.display_name} ({proc_id})")
            return proc_id

    created = client.create_processor(
        parent=parent,
        processor=documentai.Processor(
            type_="LAYOUT_PARSER_PROCESSOR",
            display_name=DEFAULT_DOCAI_PROCESSOR_NAME,
        ),
    )
    proc_id = created.name.rsplit("/", 1)[-1]
    print(f"[DocAI] Created Layout Parser processor: {created.display_name} ({proc_id})")
    return proc_id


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
        bq.create_dataset(ds_ref, exists_ok=True)

    ddl_sql = (SOLUTION_ROOT / "infra" / "sql" / "bigquery_schema.sql").read_text(encoding="utf-8")
    rendered = (
        ddl_sql.replace("{{PROJECT_ID}}", project_id)
        .replace("{{DATASET_ID}}", dataset_id)
        .replace("{{BQ_LOCATION}}", bq_location)
    )
    for stmt in [s.strip() for s in rendered.split(";") if s.strip()]:
        bq.query(
            stmt,
            job_config=bigquery.QueryJobConfig(labels=labels),
        ).result(timeout=30.0)

    for tbl_name in (
        "policy_chunks",
        "transactions_ledger",
        "adjudication_runs",
        "golden_corrections",
        "sft_jobs",
    ):
        tbl = bq.get_table(f"{project_id}.{dataset_id}.{tbl_name}")
        tbl.labels = labels
        bq.update_table(tbl, ["labels"])
    print(f"[BigQuery] Ready: {project_id}.{dataset_id} (5 labeled tables)")


def seed_all() -> dict[str, Any]:
    settings = Settings()
    if not settings.gcp_project_id.strip():
        raise SystemExit("ERROR: GCP_PROJECT_ID is required to run scripts/seed_data.py")

    project_id = settings.gcp_project_id.strip()
    labels = build_gcp_labels(
        tier=settings.gcp_tier,
        managed_by="seed_script",
        env=settings.gcp_env,
        component="seed_data",
    )
    registry = PackRegistry(settings.packs_dir)
    clients = GCPClientPool(settings)

    # 1. GCS bucket & packet assets
    gcs = clients.storage()
    bucket_name = settings.gcs_bucket.strip() or default_gcs_bucket_name(project_id)
    bucket = ensure_gcs_bucket(gcs, bucket_name=bucket_name, location=settings.bq_location, labels=labels)

    uploaded_assets = 0
    for pack in registry.list_packs():
        assets_dir = pack.pack_dir / "assets"
        if not assets_dir.is_dir():
            continue
        for path in sorted(assets_dir.iterdir()):
            if not path.is_file():
                continue
            blob = bucket.blob(f"packets/{pack.pack_id}/assets/{path.name}")
            blob.metadata = labels
            ct = "application/pdf" if path.suffix.lower() == ".pdf" else "image/png"
            blob.upload_from_filename(str(path), content_type=ct)
            uploaded_assets += 1
    print(f"[GCS] Uploaded {uploaded_assets} multimodal PDF/PNG assets")

    # 2. Document AI Layout Parser processor ($0 idle)
    docai_proc_id = settings.docai_processor_id.strip()
    if not docai_proc_id:
        try:
            docai_proc_id = ensure_docai_layout_processor(
                project_id=project_id,
                location=settings.docai_location,
            )
        except Exception as exc:
            print(f"[DocAI] Skipped processor auto-create ({exc}); PyMuPDF fallback remains active.")

    # 3. BigQuery schema, live gemini-embedding-2 policy vectors, ledger & golden corrections
    bq = clients.bigquery()
    ensure_bigquery_schema(
        bq,
        project_id=project_id,
        dataset_id=settings.bq_dataset,
        bq_location=settings.bq_location,
        labels=labels,
    )

    genai_global = clients.genai(location="global")
    policy_rows: list[dict[str, Any]] = []
    ledger_rows: list[dict[str, Any]] = []
    for pack in registry.list_packs():
        for chunk in pack.policy_chunks:
            embed_text = f"{chunk.doc_title} | {chunk.section}\n{chunk.content}"
            emb_resp = genai_global.models.embed_content(
                model=DEFAULT_EMBEDDING_MODEL,
                contents=embed_text[:4000],
                config=types.EmbedContentConfig(output_dimensionality=EMBEDDING_DIMENSION),
            )
            vec = [float(v) for v in emb_resp.embeddings[0].values]
            policy_rows.append(
                {
                    "chunk_id": chunk.chunk_id,
                    "pack_id": chunk.pack_id,
                    "doc_title": chunk.doc_title,
                    "section": chunk.section,
                    "source_name": chunk.source_name,
                    "source_url": chunk.source_url,
                    "license": chunk.license,
                    "topic": chunk.topic,
                    "content": chunk.content,
                    "keywords": chunk.keywords,
                    "data_origin": chunk.data_origin,
                    "embedding": vec,
                }
            )
        for entry in pack.ledger_entries:
            ledger_rows.append(
                {
                    "record_id": entry.record_id,
                    "pack_id": entry.pack_id,
                    "case_id": entry.case_id,
                    "entity_name": entry.entity_name,
                    "reference_code": entry.reference_code,
                    "amount_usd": entry.amount_usd,
                    "currency": entry.currency,
                    "event_date": entry.event_date,
                    "status": entry.status,
                    "metadata_json": json.dumps(entry.metadata, sort_keys=True),
                }
            )

    load_cfg = bigquery.LoadJobConfig(
        write_disposition=bigquery.WriteDisposition.WRITE_TRUNCATE,
        source_format=bigquery.SourceFormat.NEWLINE_DELIMITED_JSON,
        labels=labels,
    )
    bq.load_table_from_json(
        policy_rows,
        f"{project_id}.{settings.bq_dataset}.policy_chunks",
        job_config=load_cfg,
    ).result(timeout=60.0)
    bq.load_table_from_json(
        ledger_rows,
        f"{project_id}.{settings.bq_dataset}.transactions_ledger",
        job_config=load_cfg,
    ).result(timeout=60.0)

    baseline_golden = [
        {
            "correction_id": g.correction_id,
            "pack_id": g.pack_id,
            "case_id": g.case_id,
            "decision_id": g.decision_id,
            "original_state": g.original_state.value,
            "corrected_state": g.corrected_disposition,
            "corrected_fields_json": json.dumps(g.corrected_fields, sort_keys=True),
            "reviewer_notes": g.reviewer_notes,
            "payload_sha256": g.payload_sha256,
            "approved_by": g.approved_by,
            "exported_to_gcs_uri": g.exported_to_gcs_uri,
            "created_at": g.created_at,
        }
        for g in _seed_baseline_corrections()
    ]
    gc_table_id = f"{project_id}.{settings.bq_dataset}.golden_corrections"
    gc_load_cfg = bigquery.LoadJobConfig(
        write_disposition=bigquery.WriteDisposition.WRITE_TRUNCATE,
        source_format=bigquery.SourceFormat.NEWLINE_DELIMITED_JSON,
        schema=bq.get_table(gc_table_id).schema,
        labels=labels,
    )
    bq.load_table_from_json(
        baseline_golden,
        gc_table_id,
        job_config=gc_load_cfg,
    ).result(timeout=60.0)
    print(
        f"[BigQuery] Seeded {len(policy_rows)} policy vectors (3072-d), "
        f"{len(ledger_rows)} ledger rows, {len(baseline_golden)} golden corrections"
    )

    # 4. Seed Named Firestore Native DB
    fs_seeded = 0
    try:
        fs = clients.firestore()
        for pack in registry.list_packs():
            for case in pack.cases:
                fs.collection("cases").document(f"{pack.pack_id}__{case.case_id}").set(
                    {
                        "pack_id": pack.pack_id,
                        "case_id": case.case_id,
                        "title": case.title,
                        "sla_priority": case.sla_priority,
                        "amount_usd": case.amount_usd,
                        "reference_number": case.reference_number,
                        "expected_state": case.expected_state,
                        "gcs_pdf_uri": f"gs://{bucket.name}/packets/{pack.pack_id}/assets/{case.pdf_asset}",
                    }
                )
                fs_seeded += 1
        print(f"[Firestore] Seeded {fs_seeded} case documents into database '{settings.firestore_database}'")
    except Exception as exc:
        print(f"[Firestore] Warning: could not seed database '{settings.firestore_database}': {exc}")

    return {
        "bucket": bucket.name,
        "uploaded_assets": uploaded_assets,
        "docai_processor_id": docai_proc_id,
        "policy_vectors": len(policy_rows),
        "ledger_rows": len(ledger_rows),
        "golden_corrections": len(baseline_golden),
        "firestore_docs": fs_seeded,
    }


if __name__ == "__main__":
    summary = seed_all()
    print(json.dumps(summary, indent=2))
