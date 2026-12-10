"""Active-Learning Golden Corrections Store, GCS JSONL Exporter & Vertex AI SFT Job Launcher."""

from __future__ import annotations

import hashlib
import json
import threading
import uuid
from datetime import datetime, timezone
from typing import Any

from app.core.config import DEFAULT_SFT_BASE_MODEL, Settings
from app.core.gcp_clients import GCPClientPool
from app.core.models import (
    GoldenCorrectionRecord,
    PacketAdjudicationState,
    SFTFlywheelState,
    SFTJobRecord,
)
from app.core.pricing import build_sft_pareto_curve


def _seed_baseline_corrections() -> list[GoldenCorrectionRecord]:
    """Zero-empty-state starter golden corrections across packs so SFT Factory renders immediately."""
    samples = [
        (
            "gc_seed_cus_01",
            "customs_sft_factory",
            "cus_c02",
            "hitl_seed_01",
            PacketAdjudicationState.HITL_REVIEW_REQUIRED,
            "CORRECT_AND_APPROVE",
            {"hts_line_1": "8480.71.80", "hts_line_2": "8477.90.86", "amortized_assist_usd": 1850.0},
            "Split lumped tooling invoice into 2 HTS tariff lines and apportioned buyer-supplied CAD mold assists per 19 CFR 152.103(b).",
            "broker_lead@enterprise.example",
        ),
        (
            "gc_seed_cus_02",
            "customs_sft_factory",
            "cus_c03",
            "hitl_seed_02",
            PacketAdjudicationState.HITL_REVIEW_REQUIRED,
            "ESCALATE_SIU_FRAUD",
            {"observed_origin": "CN", "declared_origin": "VN", "scale_weight_kg": 710.0},
            "Confirmed container pallet stencil MADE IN CHINA (CN) and 710 KG scale readout overriding invoice declaration.",
            "cbp_compliance@enterprise.example",
        ),
        (
            "gc_seed_fnol_01",
            "auto_fnol_claims",
            "fnol_c02",
            "hitl_seed_03",
            PacketAdjudicationState.HITL_REVIEW_REQUIRED,
            "ESCALATE_SIU_FRAUD",
            {"photo_impact": "FRONT_LEFT", "audio_claim": "REAR_END", "photo_lighting": "DAYLIGHT_1115AM"},
            "Confirmed cross-modal contradiction on Claim #C-904; escalated to Special Investigations Unit.",
            "siu_lead@enterprise.example",
        ),
        (
            "gc_seed_pa_01",
            "healthcare_prior_auth",
            "pa_c03",
            "hitl_seed_04",
            PacketAdjudicationState.HITL_REVIEW_REQUIRED,
            "ESCALATE_MEDICAL_DIRECTOR",
            {"conservative_pt_weeks": 0, "red_flags": False, "clinician_peer_to_peer": True},
            "4-day acute uncomplicated back pain routed to Medical Director peer-to-peer review (allow_auto_denial=false).",
            "ur_nurse_lead@enterprise.example",
        ),
        (
            "gc_seed_reg_01",
            "reg_e_disputes",
            "dis_c02",
            "hitl_seed_05",
            PacketAdjudicationState.HITL_REVIEW_REQUIRED,
            "APPROVE_DRAFT",
            {"provisional_credit_usd": 1250.0, "cfr_citation": "12 CFR 1026.13"},
            "Verified EuroRail cancellation notice above $500 HITL cap; approved provisional credit.",
            "card_ops_vp@enterprise.example",
        ),
    ]
    out: list[GoldenCorrectionRecord] = []
    for cid, pid, case_id, did, orig, disp, fields, notes, reviewer in samples:
        digest = hashlib.sha256(f"{cid}:{pid}:{case_id}".encode()).hexdigest()
        out.append(
            GoldenCorrectionRecord(
                correction_id=cid,
                pack_id=pid,
                case_id=case_id,
                decision_id=did,
                original_state=orig,
                corrected_disposition=disp,
                corrected_fields=fields,
                reviewer_notes=notes,
                payload_sha256=digest,
                approved_by=reviewer,
            )
        )
    return out


class ActiveLearningSFTExporter:
    """Manages Golden Corrections, Vertex AI SFT JSONL Export & Supervised Fine-Tuning Job Tracking."""

    def __init__(
        self,
        *,
        settings: Settings,
        clients: GCPClientPool | None = None,
    ) -> None:
        self._settings = settings
        self._clients = clients
        self._lock = threading.Lock()
        self._corrections: list[GoldenCorrectionRecord] = _seed_baseline_corrections()
        self._jobs: dict[str, SFTJobRecord] = {}

    def list_corrections(self, *, pack_id: str | None = None) -> list[GoldenCorrectionRecord]:
        with self._lock:
            items = list(self._corrections)
        if pack_id:
            items = [c for c in items if c.pack_id == pack_id]
        return sorted(items, key=lambda c: c.created_at, reverse=True)

    def list_jobs(self, *, pack_id: str | None = None) -> list[SFTJobRecord]:
        with self._lock:
            items = list(self._jobs.values())
        if pack_id:
            items = [j for j in items if j.pack_id == pack_id]
        return sorted(items, key=lambda j: j.created_at, reverse=True)

    def append_correction(
        self,
        *,
        pack_id: str,
        case_id: str,
        decision_id: str,
        original_state: PacketAdjudicationState,
        corrected_disposition: str,
        corrected_fields: dict[str, Any],
        reviewer_notes: str,
        payload_sha256: str,
        approved_by: str,
    ) -> GoldenCorrectionRecord:
        rec = GoldenCorrectionRecord(
            correction_id=f"gc_{uuid.uuid4().hex[:10]}",
            pack_id=pack_id,
            case_id=case_id,
            decision_id=decision_id,
            original_state=original_state,
            corrected_disposition=corrected_disposition,
            corrected_fields=dict(corrected_fields or {}),
            reviewer_notes=reviewer_notes,
            payload_sha256=payload_sha256,
            approved_by=approved_by,
        )
        with self._lock:
            self._corrections.append(rec)

        if self._settings.demo_mode == "live" and self._settings.gcp_project_id.strip() and self._clients:
            try:
                from google.cloud import bigquery

                bq = self._clients.bigquery()
                table_id = f"{self._settings.gcp_project_id}.{self._settings.bq_dataset}.golden_corrections"
                row = {
                    "correction_id": rec.correction_id,
                    "pack_id": rec.pack_id,
                    "case_id": rec.case_id,
                    "decision_id": rec.decision_id,
                    "original_state": rec.original_state.value,
                    "corrected_state": rec.corrected_disposition,
                    "corrected_fields_json": json.dumps(rec.corrected_fields, sort_keys=True),
                    "reviewer_notes": rec.reviewer_notes,
                    "payload_sha256": rec.payload_sha256,
                    "approved_by": rec.approved_by,
                    "exported_to_gcs_uri": rec.exported_to_gcs_uri,
                    "created_at": rec.created_at,
                }
                job_cfg = bigquery.LoadJobConfig(
                    write_disposition=bigquery.WriteDisposition.WRITE_APPEND,
                    source_format=bigquery.SourceFormat.NEWLINE_DELIMITED_JSON,
                    schema=bq.get_table(table_id).schema,
                    labels=self._settings.gcp_labels(component="sft_flywheel"),
                )
                bq.load_table_from_json([row], table_id, job_config=job_cfg).result(timeout=15.0)
            except Exception:
                pass
        return rec

    def format_vertex_sft_jsonl(self, *, pack_id: str | None = None) -> tuple[str, int, str]:
        """Serialize golden corrections into official Vertex AI Gemini SFT JSONL format."""
        records = self.list_corrections(pack_id=pack_id)
        lines: list[str] = []
        for rec in records:
            user_prompt = (
                f"Adjudicate packet {rec.case_id} in pack {rec.pack_id}. "
                f"Initial AI gate state: {rec.original_state.value}. "
                "Provide calibrated reviewer disposition, extracted structured fields, and policy rationale."
            )
            model_target = json.dumps(
                {
                    "disposition": rec.corrected_disposition,
                    "corrected_fields": rec.corrected_fields,
                    "rationale": rec.reviewer_notes,
                    "verified_sha256": rec.payload_sha256[:16],
                },
                sort_keys=True,
            )
            example = {
                "contents": [
                    {"role": "user", "parts": [{"text": user_prompt}]},
                    {"role": "model", "parts": [{"text": model_target}]},
                ]
            }
            lines.append(json.dumps(example, ensure_ascii=True))
        jsonl_body = "\n".join(lines) + ("\n" if lines else "")
        digest = hashlib.sha256(jsonl_body.encode("utf-8")).hexdigest()
        return jsonl_body, len(lines), digest

    def export_golden_jsonl(self, *, pack_id: str = "customs_sft_factory") -> dict[str, Any]:
        """Export Golden Corrections to GCS SFT JSONL (when live) or local preview + advance SFTJob FSM."""
        jsonl_body, count, digest = self.format_vertex_sft_jsonl(pack_id=None if pack_id == "all" else pack_id)
        if count == 0:
            jsonl_body, count, digest = self.format_vertex_sft_jsonl(pack_id=None)

        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        blob_path = f"sft_jsonl/{pack_id}/golden_{ts}.jsonl"
        bucket_name = self._settings.resolved_gcs_bucket
        gcs_uri = f"gs://{bucket_name}/{blob_path}"
        uploaded_live = False

        if self._settings.demo_mode == "live" and self._settings.gcp_project_id.strip() and self._clients:
            try:
                gcs = self._clients.storage()
                bucket = gcs.bucket(bucket_name)
                blob = bucket.blob(blob_path)
                blob.metadata = self._settings.gcp_labels(component="sft_flywheel")
                blob.upload_from_string(jsonl_body, content_type="application/jsonl")
                uploaded_live = True
            except Exception:
                uploaded_live = False

        job = SFTJobRecord(
            job_id=f"sft_{uuid.uuid4().hex[:10]}",
            pack_id=pack_id,
            base_model=DEFAULT_SFT_BASE_MODEL,
            example_count=count,
            gcs_jsonl_uri=gcs_uri,
            jsonl_sha256=digest,
        )
        job.advance_to(SFTFlywheelState.JSONL_EXPORTED)

        with self._lock:
            self._jobs[job.job_id] = job

        return {
            "job": job.model_dump(),
            "uploaded_live_gcs": uploaded_live,
            "example_count": count,
            "jsonl_sha256": digest,
            "preview_lines": jsonl_body.splitlines()[:3],
            "pareto_curve": build_sft_pareto_curve(golden_examples_count=max(40, count * 20)),
        }

    def launch_sft_tuning(
        self,
        *,
        job_id: str,
        base_model: str = DEFAULT_SFT_BASE_MODEL,
        execute_live_tuning: bool = False,
    ) -> dict[str, Any]:
        """Submit or dry-run a Vertex AI Supervised Fine-Tuning job from an exported Golden JSONL job."""
        with self._lock:
            if job_id not in self._jobs:
                raise KeyError(f"Unknown SFT job_id: {job_id!r}")
            job = self._jobs[job_id].model_copy(deep=True)

        job.base_model = base_model
        live_submitted = False
        if (
            execute_live_tuning
            and self._settings.demo_mode == "live"
            and self._settings.gcp_project_id.strip()
            and self._clients is not None
        ):
            try:
                from google.genai import types

                genai_client = self._clients.genai(location=self._settings.gcp_region)
                tuning_job = genai_client.tunings.tune(
                    base_model=base_model,
                    training_dataset=types.TuningDataset(gcs_uri=job.gcs_jsonl_uri),
                    config=types.CreateTuningJobConfig(
                        tuned_model_display_name=f"acc01-{job.pack_id}-{job.job_id}",
                        epoch_count=3,
                    ),
                )
                job.vertex_job_resource = str(getattr(tuning_job, "name", "") or f"tuningJobs/{job.job_id}")
                live_submitted = True
            except Exception as exc:
                job.vertex_job_resource = f"preview/tuningJobs/{job.job_id} ({type(exc).__name__})"
        else:
            job.vertex_job_resource = f"projects/your-gcp-project/locations/{self._settings.gcp_region}/tuningJobs/{job.job_id}"

        job.advance_to(SFTFlywheelState.TUNING_SUBMITTED)
        with self._lock:
            self._jobs[job.job_id] = job

        return {
            "job": job.model_dump(),
            "live_tuning_submitted": live_submitted,
            "pareto_curve": build_sft_pareto_curve(golden_examples_count=max(80, job.example_count * 24)),
        }
