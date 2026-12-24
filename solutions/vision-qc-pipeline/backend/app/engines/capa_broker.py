"""Firestore Two-Click SHA-256 QA Supervisor Override / CAPA Broker, Run Ledger & NCR PDF."""

from __future__ import annotations

import logging
import secrets
import uuid
from typing import Any

import httpx
import pymupdf

from app.core.config import Settings
from app.core.dlp_guard import scrub_text_offline
from app.core.gcp_clients import GCPClientPool
from app.core.models import (
    CAPARecord,
    QCDispositionState,
    QCOverrideState,
    QCRunSummary,
    compute_payload_sha256,
    utc_now_iso,
)
from app.core.qc_gate import validate_override_action
from app.core.ssrf_guard import validate_qms_webhook_url
from app.packs.loader import PackRegistry

logger = logging.getLogger(__name__)


class CAPAConflictError(ValueError):
    """Raised on SHA-256 / approval-token mismatch or invalid QCOverrideState transition (HTTP 409)."""


def seed_baseline_run_summaries() -> list[QCRunSummary]:
    return [
        QCRunSummary(
            run_id="run_seed_pcb01",
            pack_id="pcb_electronics_qc",
            scenario_id="pcb_s01",
            engine_id="adk_vision_qc_pipeline",
            lot_id="LOT-SMT-2026-4091",
            line_id="SMT-LINE-04",
            decision_state=QCDispositionState.PASS,
            critical_count=0,
            minor_count=0,
            citation_precision=1.0,
            summary="Clean SMT assembly PCB-SN-4091 passed pre-LLM quality gate and visual audit with zero defects [FAA:14CFR21.137-QUALITY].",
        ),
        QCRunSummary(
            run_id="run_seed_ret02",
            pack_id="retail_shelf_planogram",
            scenario_id="ret_s02",
            engine_id="adk_vision_qc_pipeline",
            lot_id="AUDIT-S104-A07-02",
            line_id="AISLE-07",
            decision_state=QCDispositionState.CRITICAL_REJECT,
            critical_count=1,
            minor_count=2,
            citation_precision=1.0,
            summary="Quarantined breached Greek Yogurt carton alongside 3 OOS gaps and stale $1.99 tag (56.2% planogram) [FDA:21CFR117.80-CGMP].",
        ),
        QCRunSummary(
            run_id="run_seed_con03",
            pack_id="construction_surface_qc",
            scenario_id="con_s03",
            engine_id="adk_vision_qc_pipeline",
            lot_id="INSP-PB12-S4-03",
            line_id="PIER-B12",
            decision_state=QCDispositionState.IMAGE_QUALITY_REJECTED,
            critical_count=0,
            minor_count=0,
            citation_precision=1.0,
            summary="Rejected severely underexposed and blurred Pier B-12 drone frame pre-Vision/pre-LLM at $0.00000 [SOP:CIV-IMG-GATE].",
        ),
    ]


class CAPABroker:
    """Persists two-click SHA-256 NCR/CAPA records & run summaries in Firestore (or local memory)."""

    def __init__(self, *, settings: Settings, registry: PackRegistry, clients: GCPClientPool) -> None:
        self.settings = settings
        self.registry = registry
        self.clients = clients
        self._records: dict[str, CAPARecord] = {}
        self._runs: list[QCRunSummary] = seed_baseline_run_summaries()

    def _use_firestore(self) -> bool:
        return self.settings.demo_mode == "live" and self.settings.live_capable

    def record_run(self, summary: QCRunSummary) -> QCRunSummary:
        scrubbed, _ = scrub_text_offline(summary.summary)
        clean = summary.model_copy(update={"summary": scrubbed})
        self._runs = [r for r in self._runs if r.run_id != clean.run_id]
        self._runs.insert(0, clean)
        if self._use_firestore():
            try:
                self.clients.firestore().collection("qc_runs").document(clean.run_id).set(clean.model_dump())
            except Exception as exc:
                logger.warning("Firestore qc_runs write failed (kept in memory): %s", exc)
        return clean

    def list_runs(self, *, pack_id: str | None = None) -> list[QCRunSummary]:
        items = list(self._runs)
        if self._use_firestore():
            try:
                docs = self.clients.firestore().collection("qc_runs").limit(60).stream()
                seen = {r.run_id for r in items}
                for d in docs:
                    try:
                        rec = QCRunSummary.model_validate(d.to_dict() or {})
                        if rec.run_id not in seen:
                            items.append(rec)
                            seen.add(rec.run_id)
                    except Exception:
                        continue
            except Exception as exc:
                logger.warning("Firestore qc_runs read failed, returning local cache: %s", exc)
        if pack_id:
            items = [r for r in items if r.pack_id == pack_id]
        items.sort(key=lambda r: r.recorded_at, reverse=True)
        return items

    def list_records(self, *, pack_id: str | None = None) -> list[CAPARecord]:
        items = list(self._records.values())
        if self._use_firestore():
            try:
                docs = self.clients.firestore().collection("capa_records").limit(80).stream()
                seen = {r.capa_id for r in items}
                for d in docs:
                    try:
                        rec = CAPARecord.model_validate(d.to_dict() or {})
                        if rec.capa_id not in seen:
                            items.append(rec)
                            seen.add(rec.capa_id)
                    except Exception:
                        continue
            except Exception as exc:
                logger.warning("Firestore capa_records read failed, returning local cache: %s", exc)
        if pack_id:
            items = [r for r in items if r.pack_id == pack_id]
        items.sort(key=lambda r: r.dispatched_at or r.approved_at or r.created_at, reverse=True)
        return items

    def get_record(self, capa_id: str) -> CAPARecord:
        if capa_id in self._records:
            return self._records[capa_id]
        if self._use_firestore():
            try:
                doc = self.clients.firestore().collection("capa_records").document(capa_id).get()
                if doc.exists:
                    rec = CAPARecord.model_validate(doc.to_dict() or {})
                    self._records[capa_id] = rec
                    return rec
            except Exception as exc:
                logger.warning("Firestore capa_records lookup failed: %s", exc)
        raise KeyError(f"Unknown CAPA record: {capa_id!r}")

    @staticmethod
    def _canonical_payload(
        *,
        run_id: str,
        pack_id: str,
        scenario_id: str,
        lot_id: str,
        original_state: QCDispositionState,
        action: str,
        defect_codes: list[str],
        justification: str,
    ) -> dict[str, Any]:
        return {
            "run_id": run_id,
            "pack_id": pack_id,
            "scenario_id": scenario_id,
            "lot_id": lot_id,
            "original_state": original_state.value,
            "action": action,
            "defect_codes": sorted(set(defect_codes)),
            "justification": justification,
            "allow_critical_auto_pass": False,
        }

    def create_draft(
        self,
        *,
        run_id: str,
        pack_id: str,
        scenario_id: str,
        lot_id: str,
        original_state: QCDispositionState,
        action: str,
        operator_id: str = "QA-INSP-01",
        justification: str = "",
        defect_codes: list[str] | None = None,
    ) -> CAPARecord:
        self.registry.get_pack(pack_id)
        if original_state == QCDispositionState.PASS:
            raise ValueError("Cannot open a CAPA/override ticket for a PASS disposition.")
        validated_action = validate_override_action(original_state, action)
        clean_just, _ = scrub_text_offline(justification or "")
        clean_op, _ = scrub_text_offline(operator_id or "QA-INSP-01")
        codes = sorted({c.strip().upper() for c in (defect_codes or []) if c.strip()})

        digest = compute_payload_sha256(
            self._canonical_payload(
                run_id=run_id,
                pack_id=pack_id,
                scenario_id=scenario_id,
                lot_id=lot_id,
                original_state=original_state,
                action=validated_action,
                defect_codes=codes,
                justification=clean_just,
            )
        )
        short_hex = uuid.uuid4().hex[:8].upper()
        rec = CAPARecord(
            capa_id=f"capa_{uuid.uuid4().hex[:10]}",
            ticket_number=f"NCR-2026-{short_hex[:6]}",
            run_id=run_id,
            pack_id=pack_id,
            scenario_id=scenario_id,
            lot_id=lot_id or "LOT-UNSPECIFIED",
            original_state=original_state,
            action=validated_action,
            state=QCOverrideState.OVERRIDE_DRAFTED,
            operator_id=clean_op or "QA-INSP-01",
            justification=clean_just,
            defect_codes=codes,
            payload_sha256=digest,
            approval_token=secrets.token_urlsafe(24),
            created_at=utc_now_iso(),
        )
        self._persist_record(rec)
        return rec

    def approve_draft(
        self,
        *,
        capa_id: str,
        approver_id: str,
        payload_sha256: str,
        approval_token: str,
    ) -> CAPARecord:
        rec = self.get_record(capa_id)
        if rec.state != QCOverrideState.OVERRIDE_DRAFTED:
            raise CAPAConflictError(
                f"Cannot approve CAPA {capa_id} in state {rec.state.value}; expected OVERRIDE_DRAFTED."
            )
        if not secrets.compare_digest(rec.payload_sha256, (payload_sha256 or "").strip()):
            raise CAPAConflictError("Payload SHA-256 mismatch; draft was modified or stale.")
        if not secrets.compare_digest(rec.approval_token, (approval_token or "").strip()):
            raise CAPAConflictError("Approval token mismatch.")

        clean_approver, _ = scrub_text_offline(approver_id or "QA-SUP-01")
        updated = rec.model_copy(
            update={
                "state": QCOverrideState.SUPERVISOR_APPROVED,
                "approver_id": clean_approver or "QA-SUP-01",
                "approved_at": utc_now_iso(),
            }
        )
        self._persist_record(updated)
        return updated

    def dispatch_draft(
        self,
        *,
        capa_id: str,
        payload_sha256: str,
        approval_token: str,
        webhook_url: str = "",
    ) -> CAPARecord:
        # Pre-mutation SSRF validation: fail closed BEFORE mutating Firestore or FSM state.
        validated_webhook = validate_qms_webhook_url(
            webhook_url or self.settings.qms_webhook_url,
            resolve_dns=False,
        )
        rec = self.get_record(capa_id)
        if rec.state != QCOverrideState.SUPERVISOR_APPROVED:
            raise CAPAConflictError(
                f"Cannot dispatch CAPA {capa_id} in state {rec.state.value}; expected SUPERVISOR_APPROVED."
            )
        if not secrets.compare_digest(rec.payload_sha256, (payload_sha256 or "").strip()):
            raise CAPAConflictError("Payload SHA-256 mismatch; approval invalidated.")
        if not secrets.compare_digest(rec.approval_token, (approval_token or "").strip()):
            raise CAPAConflictError("Approval token mismatch.")

        status = "recorded_in_firestore" if self._use_firestore() else "recorded_local_replay"
        if validated_webhook and self._use_firestore():
            try:
                with httpx.Client(timeout=8.0, follow_redirects=False) as hc:
                    resp = hc.post(
                        validated_webhook,
                        json={
                            "ticket_number": rec.ticket_number,
                            "capa_id": rec.capa_id,
                            "pack_id": rec.pack_id,
                            "scenario_id": rec.scenario_id,
                            "lot_id": rec.lot_id,
                            "original_state": rec.original_state.value,
                            "action": rec.action,
                            "defect_codes": rec.defect_codes,
                            "payload_sha256": rec.payload_sha256,
                            "approver_id": rec.approver_id,
                        },
                    )
                    status = f"webhook_http_{resp.status_code}"
            except Exception as exc:
                status = f"webhook_queued_retry:{type(exc).__name__}"

        updated = rec.model_copy(
            update={
                "state": QCOverrideState.CAPA_DISPATCHED,
                "webhook_url": validated_webhook,
                "webhook_status": status,
                "dispatched_at": utc_now_iso(),
            }
        )
        self._persist_record(updated)
        if self._use_firestore():
            self._append_bq_capa(updated)
        return updated

    def _persist_record(self, rec: CAPARecord) -> None:
        self._records[rec.capa_id] = rec
        if self._use_firestore():
            try:
                self.clients.firestore().collection("capa_records").document(rec.capa_id).set(rec.model_dump())
            except Exception as exc:
                logger.warning("Firestore capa_records write failed (kept in memory): %s", exc)

    def _append_bq_capa(self, rec: CAPARecord) -> None:
        try:
            from google.cloud import bigquery

            bq = self.clients.bigquery()
            table_fqn = f"{self.settings.gcp_project_id}.{self.settings.bq_dataset}.capa_records"
            row = {
                "capa_id": rec.capa_id,
                "ticket_number": rec.ticket_number,
                "run_id": rec.run_id,
                "pack_id": rec.pack_id,
                "scenario_id": rec.scenario_id,
                "lot_id": rec.lot_id,
                "original_state": rec.original_state.value,
                "action": rec.action,
                "state": rec.state.value,
                "operator_id": rec.operator_id,
                "approver_id": rec.approver_id,
                "payload_sha256": rec.payload_sha256,
                "recorded_at": rec.dispatched_at or utc_now_iso(),
            }
            bq.load_table_from_json(
                [row],
                table_fqn,
                job_config=bigquery.LoadJobConfig(
                    write_disposition=bigquery.WriteDisposition.WRITE_APPEND,
                    source_format=bigquery.SourceFormat.NEWLINE_DELIMITED_JSON,
                    schema=bq.get_table(table_fqn).schema,
                    labels=self.settings.gcp_labels(component="capa_audit"),
                ),
            ).result(timeout=20.0)
        except Exception as exc:
            logger.warning("Non-fatal BigQuery capa_records append failure: %s", exc)

    def render_ncr_pdf(self, capa_id: str) -> bytes:
        """Render a printable Non-Conformance Report (NCR) / CAPA PDF using PyMuPDF."""
        rec = self.get_record(capa_id)
        pack = self.registry.get_pack(rec.pack_id)

        doc = pymupdf.open()
        page = doc.new_page(width=612, height=792)

        # Warm terracotta/forest executive banner
        page.draw_rect(pymupdf.Rect(36, 36, 576, 114), color=(0.56, 0.24, 0.16), fill=(0.56, 0.24, 0.16))
        page.insert_text(
            (50, 68),
            "NON-CONFORMANCE REPORT (NCR) & CAPA TICKET",
            fontsize=14,
            color=(1, 1, 1),
        )
        page.insert_text(
            (50, 92),
            f"Google Cloud Automated Visual QC Pipeline (STR-10) · {pack.title}",
            fontsize=10,
            color=(0.98, 0.92, 0.88),
        )

        meta_rows = [
            ("Ticket Number", rec.ticket_number),
            ("CAPA State", rec.state.value),
            ("Original Disposition", rec.original_state.value),
            ("Approved Action", rec.action),
            ("Facility / Industry", f"{pack.facility_label} · {pack.industry}"),
            ("Scenario / Run ID", f"{rec.scenario_id} ({rec.run_id})"),
            ("Lot / Audit ID", rec.lot_id),
            ("Defect Codes", ", ".join(rec.defect_codes) if rec.defect_codes else "None (policy/quality gate)"),
            ("Operator ID", rec.operator_id),
            ("QA Supervisor Approver", rec.approver_id or "Pending Two-Click Approval"),
            ("Payload SHA-256", rec.payload_sha256),
            ("Webhook Status", rec.webhook_status or "Not dispatched"),
            ("Created (UTC)", rec.created_at),
            ("Approved (UTC)", rec.approved_at or "Pending"),
            ("Dispatched (UTC)", rec.dispatched_at or "Pending"),
        ]
        y = 134.0
        for label, value in meta_rows:
            page.insert_text((44, y + 12), f"{label}:", fontsize=9.2, color=(0.35, 0.24, 0.16))
            page.insert_textbox(
                pymupdf.Rect(190, y, 568, y + 22),
                str(value),
                fontsize=9.0,
                color=(0.12, 0.14, 0.17),
            )
            page.draw_line((44, y + 21), (568, y + 21), color=(0.88, 0.85, 0.80), width=0.5)
            y += 24.0

        y += 12.0
        page.insert_text((44, y + 10), "Justification & Corrective Action Notes", fontsize=11, color=(0.56, 0.24, 0.16))
        y += 18.0
        page.draw_rect(pymupdf.Rect(44, y, 568, y + 96), color=(0.94, 0.91, 0.87), fill=(0.96, 0.94, 0.91))
        page.insert_textbox(
            pymupdf.Rect(54, y + 10, 558, y + 88),
            rec.justification or "Standard deterministic QC quarantine and formal disposition review.",
            fontsize=9.2,
            color=(0.16, 0.16, 0.18),
        )

        y += 116.0
        page.insert_text((44, y + 10), "Applicable Regulatory & SOP References", fontsize=10.5, color=(0.56, 0.24, 0.16))
        y += 18.0
        for ch in pack.spec_chunks[:4]:
            page.insert_textbox(
                pymupdf.Rect(50, y, 564, y + 18),
                f"• [{ch.citation_code}] {ch.title}",
                fontsize=8.3,
                color=(0.20, 0.22, 0.25),
            )
            y += 16.0

        page.insert_text(
            (44, 764),
            "Audit Guarantee: allow_critical_auto_pass=False enforced deterministically outside the LLM.",
            fontsize=8,
            color=(0.24, 0.40, 0.32),
        )
        pdf_bytes = doc.tobytes()
        doc.close()
        return pdf_bytes
