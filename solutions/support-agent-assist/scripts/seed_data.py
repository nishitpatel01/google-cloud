#!/usr/bin/env python3
"""Idempotent live GCP seeder for ACC-03 Support Agent Assist.

Seeds:
  1. GCS bucket (`<project>-acc03-support-agent-assist`) with uniform access,
     public access prevention, 7-day soft-delete retention, FinOps labels,
     and all pack Vision PNG assets + manifests.
  2. BigQuery dataset & 4 tables (`kb_chunks`, `support_analytics`,
     `competency_scores`, `crm_wrapup_audit`) with 6-key FinOps labels,
     Vertex AI `gemini-embedding-2` (3072-d, global) vectors for all 34 KB chunks,
     and baseline learner cohort competency rows.
  3. Named Firestore Native DB (`acc03-support-agent-assist`) collections
     `packs_catalog` and `learner_mastery`.
"""

from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

SOLUTION_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = SOLUTION_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from google.cloud import bigquery  # noqa: E402

from app.core.config import (  # noqa: E402
    DEFAULT_EMBEDDING_MODEL,
    EMBEDDING_DIMENSION,
    Settings,
)
from app.core.gcp_clients import GCPClientPool  # noqa: E402
from app.engines.adaptive_coach_agent import _default_team_roster  # noqa: E402
from app.packs.loader import PackDefinition, PackRegistry  # noqa: E402


def _strip_sql_comments(stmt: str) -> str:
    lines = [ln for ln in stmt.splitlines() if not ln.strip().startswith("--")]
    return "\n".join(lines).strip()


def seed_gcs(settings: Settings, clients: GCPClientPool, packs: list[PackDefinition]) -> None:
    storage_client = clients.storage()
    bucket_name = settings.resolved_gcs_bucket
    labels = settings.gcp_labels(component="gcs_kb_assets")

    bucket = storage_client.lookup_bucket(bucket_name)
    if bucket is None:
        print(f"[GCS] Creating secure bucket gs://{bucket_name} (location={settings.bq_location})...")
        bucket = storage_client.bucket(bucket_name)
        bucket.iam_configuration.uniform_bucket_level_access_enabled = True
        bucket.iam_configuration.public_access_prevention = "enforced"
        bucket.soft_delete_policy.retention_duration_seconds = 7 * 24 * 3600
        bucket.labels = labels
        bucket = storage_client.create_bucket(bucket, location=settings.bq_location)
    else:
        print(f"[GCS] Reusing existing bucket gs://{bucket_name}; refreshing security & FinOps labels...")
        bucket.iam_configuration.uniform_bucket_level_access_enabled = True
        bucket.iam_configuration.public_access_prevention = "enforced"
        bucket.labels = {**(bucket.labels or {}), **labels}
        bucket.patch()

    uploaded = 0
    for pack in packs:
        pack_dir = settings.packs_dir / pack.pack_id
        manifest_path = pack_dir / "corpus" / "MANIFEST.json"
        if manifest_path.is_file():
            blob = bucket.blob(f"packs/{pack.pack_id}/MANIFEST.json")
            blob.upload_from_filename(str(manifest_path), content_type="application/json")
            uploaded += 1
        assets_dir = pack_dir / "assets"
        if assets_dir.is_dir():
            for asset in sorted(assets_dir.glob("*.png")):
                blob = bucket.blob(f"packs/{pack.pack_id}/assets/{asset.name}")
                blob.upload_from_filename(str(asset), content_type="image/png")
                uploaded += 1
    print(f"[GCS] Uploaded {uploaded} artifacts to gs://{bucket_name}/packs/*")


def _embed_text(clients: GCPClientPool, text: str) -> list[float]:
    genai_client = clients.genai(location="global")
    resp = genai_client.models.embed_content(
        model=DEFAULT_EMBEDDING_MODEL,
        contents=text[:6000],
    )
    embs = getattr(resp, "embeddings", None) or []
    if not embs or not getattr(embs[0], "values", None):
        raise RuntimeError("Empty embedding vector returned by gemini-embedding-2")
    vec = [float(v) for v in embs[0].values]
    if len(vec) != EMBEDDING_DIMENSION:
        raise RuntimeError(f"Expected {EMBEDDING_DIMENSION}-d vector, got {len(vec)}")
    return vec


def seed_bigquery(settings: Settings, clients: GCPClientPool, packs: list[PackDefinition]) -> None:
    bq = clients.bigquery()
    sql_path = SOLUTION_ROOT / "infra" / "sql" / "bigquery_schema.sql"
    raw_sql = sql_path.read_text(encoding="utf-8")
    rendered = (
        raw_sql.replace("{{PROJECT_ID}}", settings.gcp_project_id)
        .replace("{{DATASET_ID}}", settings.bq_dataset)
        .replace("{{BQ_LOCATION}}", settings.bq_location)
    )

    print(f"[BQ] Applying DDL to {settings.gcp_project_id}.{settings.bq_dataset} ({settings.bq_location})...")
    for part in rendered.split(";"):
        stmt = _strip_sql_comments(part)
        if not stmt:
            continue
        cfg = bigquery.QueryJobConfig(
            labels=settings.gcp_labels(component="seed_ddl"),
        )
        bq.query(stmt, job_config=cfg).result()

    # Apply 6-key FinOps labels to dataset and all 4 tables
    ds_ref = f"{settings.gcp_project_id}.{settings.bq_dataset}"
    ds = bq.get_dataset(ds_ref)
    ds.labels = {**(ds.labels or {}), **settings.gcp_labels(component="bq_dataset")}
    bq.update_dataset(ds, ["labels"])

    for tbl_name in ("kb_chunks", "support_analytics", "competency_scores", "crm_wrapup_audit"):
        tbl = bq.get_table(f"{ds_ref}.{tbl_name}")
        tbl.labels = {**(tbl.labels or {}), **settings.gcp_labels(component=f"bq_{tbl_name}")}
        bq.update_table(tbl, ["labels"])

    # Embed all KB chunks with Vertex AI gemini-embedding-2 (3072-d, global)
    t0 = time.perf_counter()
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    kb_rows: list[dict] = []
    for pack in packs:
        for ch in pack.kb_chunks:
            embed_input = (
                f"{ch.doc_title} | {ch.section} | topic:{ch.topic} | "
                f"keywords:{', '.join(ch.keywords)}\n{ch.content}"
            )
            vec = _embed_text(clients, embed_input)
            kb_rows.append(
                {
                    "chunk_id": ch.chunk_id,
                    "pack_id": pack.pack_id,
                    "doc_title": ch.doc_title,
                    "section": ch.section,
                    "source_name": ch.source_name,
                    "source_url": ch.source_url,
                    "license": ch.license,
                    "topic": ch.topic,
                    "content": ch.content,
                    "keywords": list(ch.keywords),
                    "data_origin": ch.data_origin,
                    "embedding": vec,
                    "updated_at": now_iso,
                }
            )
    embed_s = time.perf_counter() - t0
    print(
        f"[BQ] Embedded {len(kb_rows)} KB chunks ({EMBEDDING_DIMENSION}-d via {DEFAULT_EMBEDDING_MODEL}) "
        f"in {embed_s:.1f}s; loading into {ds_ref}.kb_chunks..."
    )
    load_cfg = bigquery.LoadJobConfig(
        write_disposition=bigquery.WriteDisposition.WRITE_TRUNCATE,
        labels=settings.gcp_labels(component="seed_kb_chunks"),
    )
    bq.load_table_from_json(kb_rows, f"{ds_ref}.kb_chunks", job_config=load_cfg).result()

    # Seed baseline learner competency heatmap rows across packs
    comp_rows: list[dict] = []
    for pack in packs:
        for learner in _default_team_roster(pack):
            for topic, sc in learner.topic_scores.items():
                comp_rows.append(
                    {
                        "session_id": f"seed-{pack.pack_id[:4]}-{learner.learner_id}-{topic[:10]}",
                        "pack_id": pack.pack_id,
                        "scenario_id": f"baseline_{topic}",
                        "learner_id": learner.learner_id,
                        "learner_name": learner.learner_name,
                        "learner_role": learner.role,
                        "topic": topic,
                        "score": float(sc),
                        "certified": bool(learner.certified),
                        "passed_clauses": [],
                        "missed_clauses": [],
                        "evaluated_at": now_iso,
                    }
                )
    comp_cfg = bigquery.LoadJobConfig(
        write_disposition=bigquery.WriteDisposition.WRITE_TRUNCATE,
        labels=settings.gcp_labels(component="seed_competency_scores"),
    )
    bq.load_table_from_json(comp_rows, f"{ds_ref}.competency_scores", job_config=comp_cfg).result()
    print(f"[BQ] Seeded {len(kb_rows)} kb_chunks + {len(comp_rows)} competency_scores rows.")


def seed_firestore(settings: Settings, clients: GCPClientPool, packs: list[PackDefinition]) -> None:
    fs = clients.firestore()
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    pack_writes = 0
    learner_writes = 0
    for pack in packs:
        fs.collection("packs_catalog").document(pack.pack_id).set(
            {
                "pack_id": pack.pack_id,
                "title": pack.title,
                "industry": pack.industry,
                "kb_chunk_count": len(pack.kb_chunks),
                "ticket_count": len(pack.tickets),
                "coach_scenario_count": len(pack.coach_scenarios),
                "topics": list(pack.topics),
                "seeded_at": now_iso,
            }
        )
        pack_writes += 1
        for learner in _default_team_roster(pack):
            fs.collection("learner_mastery").document(f"{pack.pack_id}_{learner.learner_id}").set(
                learner.model_dump()
            )
            learner_writes += 1
    print(
        f"[Firestore:{settings.firestore_database}] Seeded {pack_writes} packs_catalog "
        f"+ {learner_writes} learner_mastery documents."
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Seed ACC-03 Support Agent Assist GCP resources.")
    parser.add_argument("--project", default="", help="Override GCP_PROJECT_ID")
    parser.add_argument("--skip-gcs", action="store_true")
    parser.add_argument("--skip-bq", action="store_true")
    parser.add_argument("--skip-firestore", action="store_true")
    args = parser.parse_args()

    settings = Settings()
    if args.project.strip():
        settings = settings.model_copy(update={"gcp_project_id": args.project.strip()})
    if not settings.live_capable:
        print("ERROR: Set GCP_PROJECT_ID (or pass --project <id>) to seed live GCP resources.", file=sys.stderr)
        return 1

    registry = PackRegistry(settings.packs_dir)
    packs = registry.list_packs()
    clients = GCPClientPool(settings)

    print(
        f"Seeding ACC-03 ({len(packs)} packs) into project={settings.gcp_project_id} "
        f"dataset={settings.bq_dataset} firestore_db={settings.firestore_database}..."
    )
    if not args.skip_gcs:
        seed_gcs(settings, clients, packs)
    if not args.skip_bq:
        seed_bigquery(settings, clients, packs)
    if not args.skip_firestore:
        seed_firestore(settings, clients, packs)

    print("ACC-03 live seeding complete.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
