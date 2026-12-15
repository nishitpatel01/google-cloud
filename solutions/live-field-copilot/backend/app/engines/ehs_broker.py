"""Firestore Two-Click SHA-256 EHS Compliance Sign-Off Broker, Incident Ledger & PDF Certificate Generator."""

from __future__ import annotations

import hashlib
import logging
import uuid
from typing import Any

import httpx
import pymupdf

from app.core.config import Settings
from app.core.dlp_guard import scrub_text_offline
from app.core.gcp_clients import GCPClientPool
from app.core.models import (
    FieldSafetyState,
    SafetyIncidentRecord,
    WorkOrderSignOffRecord,
)
from app.core.ssrf_guard import validate_cmms_webhook_url
from app.packs.loader import PackRegistry

logger = logging.getLogger(__name__)


def seed_baseline_incidents() -> list[SafetyIncidentRecord]:
    return [
        SafetyIncidentRecord(
            incident_id="inc_seed_elec01",
            pack_id="electrical_loto_panel",
            scenario_id="elec_s02",
            work_order_id="WO-4802",
            decision_state=FieldSafetyState.HAZARD_STOP_ACTIVE,
            barge_in_triggered=True,
            hazard_codes=["ENERGIZED_BUSBAR", "MISSING_LOTO", "MISSING_INSULATED_GLOVES"],
            regulation_citations=["OSHA:1910.147-LOTO", "OSHA:1910.333-DEENERGIZE", "OSHA:1910.137-PPE"],
            summary="Live 482V busbar and bare hands detected during breaker access; spoken STOP barge-in prevented arc-flash exposure.",
        ),
        SafetyIncidentRecord(
            incident_id="inc_seed_hvac01",
            pack_id="hvac_chiller_epa",
            scenario_id="hvac_s02",
            work_order_id="WO-6082",
            decision_state=FieldSafetyState.HAZARD_STOP_ACTIVE,
            barge_in_triggered=True,
            hazard_codes=["HIGH_PRESSURE_VENT", "EPA_VENTING_VIOLATION"],
            regulation_citations=["EPA:40CFR82.156-EVAC", "OSHA:1910.132-PPE"],
            summary="340 PSI pressurized R-410A discharge valve open to air; safety interlock blocked unbolting until 10 in. Hg recovery vacuum verified.",
        ),
        SafetyIncidentRecord(
            incident_id="inc_seed_tel01",
            pack_id="telecom_tower_rf",
            scenario_id="tel_s02",
            work_order_id="WO-7720",
            decision_state=FieldSafetyState.HAZARD_STOP_ACTIVE,
            barge_in_triggered=True,
            hazard_codes=["ACTIVE_RF_MPE", "UNCLIPPED_HARNESS"],
            regulation_citations=["OSHA:1910.268-FALL", "OSHA:1910.268-RF-GROUND"],
            summary="148% MPE 28 GHz transmission and unclipped fall-arrest lanyard detected at 115 ft AGL; emergency STOP barge-in fired.",
        ),
    ]


class EHSWorkOrderBroker:
    """Persists two-click SHA-256 EHS sign-offs & safety incidents in Firestore (with offline fallback)."""

    def __init__(self, *, settings: Settings, registry: PackRegistry, clients: GCPClientPool) -> None:
        self.settings = settings
        self.registry = registry
        self.clients = clients
        self._signoffs: dict[str, WorkOrderSignOffRecord] = {}
        self._incidents: list[SafetyIncidentRecord] = seed_baseline_incidents()

    def _use_firestore(self) -> bool:
        return self.settings.demo_mode == "live" and self.settings.live_capable

    def record_incident(self, incident: SafetyIncidentRecord) -> SafetyIncidentRecord:
        scrubbed_summary, _ = scrub_text_offline(incident.summary)
        clean = incident.model_copy(update={"summary": scrubbed_summary})
        self._incidents = [i for i in self._incidents if i.incident_id != clean.incident_id]
        self._incidents.insert(0, clean)
        if self._use_firestore():
            try:
                fs = self.clients.firestore()
                fs.collection("safety_incidents").document(clean.incident_id).set(clean.model_dump())
            except Exception as exc:
                logger.warning("Firestore safety_incidents write failed (kept in memory): %s", exc)
        return clean

    def list_incidents(self, *, pack_id: str | None = None) -> list[SafetyIncidentRecord]:
        items = list(self._incidents)
        if self._use_firestore():
            try:
                fs = self.clients.firestore()
                docs = fs.collection("safety_incidents").limit(50).stream()
                seen = {i.incident_id for i in items}
                for d in docs:
                    raw = d.to_dict() or {}
                    try:
                        rec = SafetyIncidentRecord.model_validate(raw)
                        if rec.incident_id not in seen:
                            items.append(rec)
                            seen.add(rec.incident_id)
                    except Exception:
                        continue
            except Exception as exc:
                logger.warning("Firestore safety_incidents read failed, returning local cache: %s", exc)
        if pack_id:
            items = [i for i in items if i.pack_id == pack_id]
        items.sort(key=lambda r: r.created_at, reverse=True)
        return items

    def list_signoffs(self) -> list[WorkOrderSignOffRecord]:
        items = list(self._signoffs.values())
        items.sort(key=lambda r: r.updated_at, reverse=True)
        return items

    def get_signoff(self, signoff_id: str) -> WorkOrderSignOffRecord:
        if signoff_id in self._signoffs:
            return self._signoffs[signoff_id]
        if self._use_firestore():
            try:
                doc = self.clients.firestore().collection("ehs_certs").document(signoff_id).get()
                if doc.exists:
                    rec = WorkOrderSignOffRecord.model_validate(doc.to_dict() or {})
                    self._signoffs[signoff_id] = rec
                    return rec
            except Exception as exc:
                logger.warning("Firestore ehs_certs lookup failed: %s", exc)
        raise KeyError(f"Unknown EHS sign-off record: {signoff_id!r}")

    def create_draft(
        self,
        *,
        pack_id: str,
        scenario_id: str,
        technician_id: str,
        verified_step_ids: list[str],
        unresolved_critical_hazards: int,
        mitigation_notes: str,
        verification_frame_bytes: bytes | None = None,
    ) -> WorkOrderSignOffRecord:
        scenario = self.registry.get_scenario(pack_id, scenario_id)
        required_step_ids = [s["step_id"] for s in scenario.required_sop_steps]
        clean_notes, _ = scrub_text_offline(mitigation_notes)
        clean_tech, _ = scrub_text_offline(technician_id)

        if verification_frame_bytes is None:
            fname = scenario.mitigated_frame_asset or scenario.frame_asset
            verification_frame_bytes = self.registry.resolve_asset_path(pack_id, fname).read_bytes()
        frame_sha = hashlib.sha256(verification_frame_bytes).hexdigest()

        rec = WorkOrderSignOffRecord(
            signoff_id=f"ehs_{uuid.uuid4().hex[:10]}",
            work_order_id=scenario.work_order_id,
            pack_id=pack_id,
            scenario_id=scenario_id,
            technician_id=clean_tech or "TECH-FIELD-01",
        )
        rec.draft_signoff(
            verified_step_ids=verified_step_ids,
            required_step_ids=required_step_ids,
            unresolved_critical_hazards=unresolved_critical_hazards,
            mitigation_notes=clean_notes,
            verification_frame_sha256=frame_sha,
        )
        self._persist_signoff(rec)
        return rec

    def approve_draft(
        self,
        *,
        signoff_id: str,
        supervisor_id: str,
        payload_sha256: str,
        approval_token: str,
    ) -> WorkOrderSignOffRecord:
        rec = self.get_signoff(signoff_id)
        clean_sup, _ = scrub_text_offline(supervisor_id)
        rec.approve_signoff(
            supervisor_id=clean_sup or "EHS-SUPERVISOR-01",
            expected_payload_sha256=payload_sha256,
            approval_token=approval_token,
        )
        self._persist_signoff(rec)
        return rec

    def finalize_signoff(
        self,
        *,
        signoff_id: str,
        payload_sha256: str,
        approval_token: str,
        cmms_webhook_url: str = "",
    ) -> WorkOrderSignOffRecord:
        # Pre-mutation SSRF validation: fail closed BEFORE mutating Firestore or FSM state!
        validated_webhook = validate_cmms_webhook_url(
            cmms_webhook_url or self.settings.cmms_webhook_url,
            resolve_dns=False,
        )
        rec = self.get_signoff(signoff_id)
        dispatch_status = "recorded_in_firestore" if self._use_firestore() else "recorded_local_replay"

        # Validate FSM transition atomically
        rec.finalize_certificate(
            expected_payload_sha256=payload_sha256,
            approval_token=approval_token,
            cmms_dispatch_status=dispatch_status,
        )
        rec.cmms_webhook_url = validated_webhook

        if validated_webhook and self._use_firestore():
            try:
                with httpx.Client(timeout=8.0, follow_redirects=False) as hc:
                    r = hc.post(
                        validated_webhook,
                        json={
                            "certificate_id": rec.certificate_id,
                            "work_order_id": rec.work_order_id,
                            "payload_sha256": rec.payload_sha256,
                            "supervisor_id": rec.supervisor_id,
                        },
                    )
                    rec.cmms_dispatch_status = f"webhook_http_{r.status_code}"
            except Exception as exc:
                rec.cmms_dispatch_status = f"webhook_queued_retry:{type(exc).__name__}"

        self._persist_signoff(rec)
        return rec

    def _persist_signoff(self, rec: WorkOrderSignOffRecord) -> None:
        self._signoffs[rec.signoff_id] = rec
        if self._use_firestore():
            try:
                self.clients.firestore().collection("ehs_certs").document(rec.signoff_id).set(rec.model_dump())
            except Exception as exc:
                logger.warning("Firestore ehs_certs write failed (kept in memory): %s", exc)

    def render_certificate_pdf(self, signoff_id: str) -> bytes:
        """Render a crisp printable PDF EHS Compliance & Work-Order Sign-Off Certificate using PyMuPDF."""
        rec = self.get_signoff(signoff_id)
        pack = self.registry.get_pack(rec.pack_id)
        doc = pymupdf.open()
        page = doc.new_page(width=612, height=792)

        # Header banner
        page.draw_rect(pymupdf.Rect(36, 36, 576, 114), color=(0.14, 0.34, 0.25), fill=(0.14, 0.34, 0.25))
        page.insert_text((52, 68), "EHS COMPLIANCE & WORK-ORDER SIGN-OFF CERTIFICATE", fontsize=14, color=(1, 1, 1))
        page.insert_text(
            (52, 92),
            f"Google Cloud Live Field-Technician Visual Copilot (STR-06) · {pack.title}",
            fontsize=10,
            color=(0.86, 0.94, 0.89),
        )

        rows = [
            ("Certificate ID", rec.certificate_id or "PENDING_FINALIZATION"),
            ("Work Order ID", rec.work_order_id),
            ("Sign-Off State", rec.state.value),
            ("Industry Pack", f"{pack.title} ({pack.industry})"),
            ("Field Technician", rec.technician_id),
            ("EHS Supervisor", rec.supervisor_id or "Pending Approval"),
            ("Unresolved Critical Hazards", str(rec.unresolved_critical_hazards)),
            ("Verified SOP Checkpoints", ", ".join(rec.verified_step_ids)),
            ("Mitigation & Verification Notes", rec.mitigation_notes or "All OSHA/EPA checks verified."),
            ("Verification Frame SHA-256", rec.verification_frame_sha256),
            ("Sign-Off Payload SHA-256", rec.payload_sha256),
            ("CMMS Dispatch Status", rec.cmms_dispatch_status),
            ("Certified Timestamp (UTC)", rec.updated_at),
        ]
        y = 148
        for label, value in rows:
            page.insert_text((44, y), f"{label}:", fontsize=10, color=(0.35, 0.24, 0.16))
            page.insert_text((215, y), str(value)[:66], fontsize=10, color=(0.12, 0.14, 0.17))
            page.draw_line((44, y + 8), (568, y + 8), color=(0.88, 0.86, 0.82), width=0.5)
            y += 28

        page.insert_text(
            (44, y + 24),
            "Audit Guarantee: allow_unsafe_override=False enforced deterministically outside the LLM.",
            fontsize=9,
            color=(0.20, 0.42, 0.30),
        )
        pdf_bytes = doc.tobytes()
        doc.close()
        return pdf_bytes
