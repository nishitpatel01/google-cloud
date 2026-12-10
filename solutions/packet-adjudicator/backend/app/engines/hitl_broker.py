"""Firestore-backed Two-Click SHA-256 HITL Reviewer Broker with SSRF-Safe Webhook & SFT Handoff."""

from __future__ import annotations

import threading
import uuid
from typing import Any

import httpx

from app.core.config import Settings
from app.core.gcp_clients import GCPClientPool
from app.core.models import (
    GoldenCorrectionRecord,
    HITLDecisionRecord,
    HITLDecisionState,
    PacketAdjudicationState,
    utc_now_iso,
)
from app.core.ssrf_guard import validate_webhook_url


class HITLDecisionBroker:
    """Manages Two-Click SHA-256 Reviewer Sign-Off FSM backed by named Firestore Native DB."""

    def __init__(
        self,
        *,
        settings: Settings,
        clients: GCPClientPool | None = None,
        sft_exporter: Any = None,
    ) -> None:
        self._settings = settings
        self._clients = clients
        self._sft_exporter = sft_exporter
        self._lock = threading.Lock()
        self._records: dict[str, HITLDecisionRecord] = {}

    def _use_firestore(self) -> bool:
        return bool(
            self._settings.demo_mode == "live"
            and self._settings.gcp_project_id.strip()
            and self._clients is not None
        )

    def _persist(self, rec: HITLDecisionRecord) -> None:
        with self._lock:
            self._records[rec.decision_id] = rec
        if self._use_firestore():
            try:
                fs = self._clients.firestore()  # type: ignore[union-attr]
                fs.collection("hitl_decisions").document(rec.decision_id).set(rec.model_dump())
                fs.collection("audit_events").document(f"evt_{uuid.uuid4().hex[:12]}").set(
                    {
                        "decision_id": rec.decision_id,
                        "pack_id": rec.pack_id,
                        "case_id": rec.case_id,
                        "state": rec.state.value,
                        "approved_by": rec.approved_by,
                        "payload_sha256": rec.payload_sha256,
                        "timestamp": utc_now_iso(),
                    }
                )
            except Exception:
                pass

    def get(self, decision_id: str) -> HITLDecisionRecord:
        with self._lock:
            if decision_id in self._records:
                return self._records[decision_id]
        if self._use_firestore():
            try:
                snap = self._clients.firestore().collection("hitl_decisions").document(decision_id).get()  # type: ignore[union-attr]
                if snap.exists:
                    rec = HITLDecisionRecord(**(snap.to_dict() or {}))
                    with self._lock:
                        self._records[decision_id] = rec
                    return rec
            except Exception:
                pass
        raise KeyError(f"Unknown HITL decision_id: {decision_id!r}")

    def list_decisions(self, *, pack_id: str | None = None) -> list[HITLDecisionRecord]:
        with self._lock:
            items = list(self._records.values())
        if pack_id:
            items = [i for i in items if i.pack_id == pack_id]
        items.sort(key=lambda r: r.updated_at, reverse=True)
        return items

    def open_review(
        self,
        *,
        pack_id: str,
        case_id: str,
        original_state: PacketAdjudicationState,
        run_id: str = "",
        letter_draft: str = "",
    ) -> HITLDecisionRecord:
        default_disp = {
            PacketAdjudicationState.AUTO_DRAFT_APPROVED: "APPROVE_DRAFT",
            PacketAdjudicationState.MISSING_INFO_REQUESTED: "REQUEST_MISSING_INFO",
            PacketAdjudicationState.POLICY_BLOCKED_INJECTION: "CONFIRM_INJECTION_BLOCK",
        }.get(original_state, "CORRECT_AND_APPROVE")

        rec = HITLDecisionRecord(
            decision_id=f"hitl_{uuid.uuid4().hex[:10]}",
            pack_id=pack_id,
            case_id=case_id,
            run_id=run_id,
            original_state=original_state,
            reviewer_disposition=default_disp,  # type: ignore[arg-type]
            letter_draft=letter_draft,
        )
        self._persist(rec)
        return rec

    def save_analyst_edits(
        self,
        decision_id: str,
        *,
        reviewer_disposition: str,
        corrected_fields: dict[str, Any],
        reviewer_notes: str,
        add_to_sft_golden: bool = True,
    ) -> HITLDecisionRecord:
        rec = self.get(decision_id)
        updated = rec.model_copy(
            update={
                "reviewer_disposition": reviewer_disposition,
                "corrected_fields": dict(corrected_fields or {}),
                "reviewer_notes": (reviewer_notes or "").strip(),
                "add_to_sft_golden": bool(add_to_sft_golden),
            }
        )
        updated.advance_to(HITLDecisionState.ANALYST_EDITED)
        self._persist(updated)
        return updated

    def approve_decision(
        self,
        decision_id: str,
        *,
        approved_by: str,
        payload_sha256: str,
    ) -> HITLDecisionRecord:
        rec = self.get(decision_id)
        updated = rec.model_copy(deep=True)
        updated.advance_to(
            HITLDecisionState.APPROVED_BY_REVIEWER,
            approved_by=approved_by,
            provided_sha256=payload_sha256,
        )
        self._persist(updated)
        return updated

    def finalize_decision(
        self,
        decision_id: str,
        *,
        payload_sha256: str,
        approval_token: str,
        webhook_url: str = "",
    ) -> tuple[HITLDecisionRecord, GoldenCorrectionRecord | None]:
        rec = self.get(decision_id)
        target_webhook = (webhook_url or self._settings.downstream_webhook_url or "").strip()

        # CRITICAL: Validate SSRF URL strictly BEFORE advancing FSM state (zero partial mutation!)
        if target_webhook:
            validate_webhook_url(target_webhook, resolve_dns=False)

        updated = rec.model_copy(deep=True)
        updated.advance_to(
            HITLDecisionState.DECISION_FINALIZED,
            provided_sha256=payload_sha256,
            provided_token=approval_token,
        )

        if target_webhook:
            try:
                with httpx.Client(timeout=5.0) as client:
                    resp = client.post(
                        target_webhook,
                        json={
                            "decision_id": updated.decision_id,
                            "pack_id": updated.pack_id,
                            "case_id": updated.case_id,
                            "disposition": updated.reviewer_disposition,
                            "payload_sha256": updated.payload_sha256,
                            "approved_by": updated.approved_by,
                        },
                    )
                updated.webhook_dispatched = 200 <= resp.status_code < 300
                updated.webhook_status = f"HTTP {resp.status_code}"
            except Exception as exc:
                updated.webhook_dispatched = False
                updated.webhook_status = f"queued_retry ({type(exc).__name__})"

        self._persist(updated)

        golden_rec: GoldenCorrectionRecord | None = None
        if updated.add_to_sft_golden and self._sft_exporter is not None:
            golden_rec = self._sft_exporter.append_correction(
                pack_id=updated.pack_id,
                case_id=updated.case_id,
                decision_id=updated.decision_id,
                original_state=updated.original_state,
                corrected_disposition=updated.reviewer_disposition,
                corrected_fields=updated.corrected_fields,
                reviewer_notes=updated.reviewer_notes,
                payload_sha256=updated.payload_sha256,
                approved_by=updated.approved_by,
            )

        return updated, golden_rec
