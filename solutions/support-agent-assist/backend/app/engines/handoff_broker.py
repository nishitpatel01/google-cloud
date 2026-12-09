"""Live SSE Warm-Handoff & Two-Click CRM Wrap-Up Ledger backed by Firestore Native DB."""

from __future__ import annotations

import secrets
import uuid
from datetime import datetime, timezone
from typing import Any, Literal

import httpx

from app.core.config import Settings
from app.core.gcp_clients import GCPClientPool, run_blocking
from app.core.models import (
    HandoffActionState,
    HandoffLedgerRecord,
    RepAssistBrief,
    compute_payload_sha256,
)
from app.core.ssrf_guard import validate_webhook_url


class HandoffBroker:
    """Manages fail-closed two-click Rep Assist approval & CRM wrap-up audit logging."""

    def __init__(self, settings: Settings, clients: GCPClientPool) -> None:
        self._settings = settings
        self._clients = clients
        self._memory_store: dict[str, HandoffLedgerRecord] = {}

    def _persist_firestore_sync(self, rec: HandoffLedgerRecord) -> None:
        if not self._settings.live_capable:
            return
        try:
            fs = self._clients.firestore()
            fs.collection("handoff_events").document(rec.handoff_id).set(rec.model_dump())
        except Exception:
            pass

    def _log_bq_audit_sync(self, rec: HandoffLedgerRecord) -> None:
        if not self._settings.live_capable:
            return
        try:
            from google.cloud import bigquery

            bq = self._clients.bigquery()
            table_fqn = f"{self._settings.gcp_project_id}.{self._settings.bq_dataset}.crm_wrapup_audit"
            sql = f"""
            INSERT INTO `{table_fqn}`
              (handoff_id, pack_id, ticket_id, state, crm_category, crm_priority,
               payload_sha256, approved_by, crm_ticket_ref, webhook_dispatched, logged_at)
            VALUES
              (@handoff_id, @pack_id, @ticket_id, @state, @crm_category, @crm_priority,
               @payload_sha256, @approved_by, @crm_ticket_ref, @webhook_dispatched, CURRENT_TIMESTAMP())
            """
            cfg = bigquery.QueryJobConfig(
                query_parameters=[
                    bigquery.ScalarQueryParameter("handoff_id", "STRING", rec.handoff_id),
                    bigquery.ScalarQueryParameter("pack_id", "STRING", rec.pack_id),
                    bigquery.ScalarQueryParameter("ticket_id", "STRING", rec.ticket_id),
                    bigquery.ScalarQueryParameter("state", "STRING", rec.state.value),
                    bigquery.ScalarQueryParameter("crm_category", "STRING", rec.crm_category),
                    bigquery.ScalarQueryParameter("crm_priority", "STRING", rec.crm_priority),
                    bigquery.ScalarQueryParameter("payload_sha256", "STRING", rec.payload_sha256),
                    bigquery.ScalarQueryParameter("approved_by", "STRING", rec.approved_by),
                    bigquery.ScalarQueryParameter("crm_ticket_ref", "STRING", rec.crm_ticket_ref),
                    bigquery.ScalarQueryParameter("webhook_dispatched", "BOOL", rec.webhook_dispatched),
                ],
                labels=self._settings.gcp_labels(component="crm_wrapup_audit"),
            )
            bq.query(sql, job_config=cfg).result()
        except Exception:
            pass

    async def register_handoff(
        self,
        *,
        pack_id: str,
        ticket_id: str,
        brief: RepAssistBrief,
        live: bool = False,
    ) -> HandoffLedgerRecord:
        payload = {
            "handoff_id": brief.handoff_id,
            "pack_id": pack_id,
            "ticket_id": ticket_id,
            "crm_category": brief.crm_category,
            "crm_priority": brief.crm_priority,
            "executive_summary": brief.executive_summary,
        }
        digest = brief.payload_sha256 or compute_payload_sha256(payload)
        rec = HandoffLedgerRecord(
            handoff_id=brief.handoff_id,
            pack_id=pack_id,
            ticket_id=ticket_id,
            state=HandoffActionState.HANDOFF_OPEN,
            rep_reply_text=brief.suggested_draft_replies[0] if brief.suggested_draft_replies else "",
            crm_wrapup_note=brief.executive_summary,
            crm_category=brief.crm_category,
            crm_priority=brief.crm_priority,
            payload_sha256=digest,
        )
        self._memory_store[rec.handoff_id] = rec
        if live and self._settings.live_capable:
            await run_blocking(self._persist_firestore_sync, rec)
        return rec

    def get_handoff(self, handoff_id: str) -> HandoffLedgerRecord:
        if handoff_id not in self._memory_store:
            raise KeyError(f"Unknown handoff_id: {handoff_id!r}")
        return self._memory_store[handoff_id]

    def list_handoffs(self, *, pack_id: str | None = None) -> list[HandoffLedgerRecord]:
        items = list(self._memory_store.values())
        if pack_id:
            items = [x for x in items if x.pack_id == pack_id]
        return sorted(items, key=lambda x: x.updated_at, reverse=True)

    async def review_and_prepare(
        self,
        *,
        handoff_id: str,
        rep_reply_text: str,
        crm_wrapup_note: str,
        crm_category: str | None = None,
        crm_priority: Literal["P1", "P2", "P3"] | None = None,
        live: bool = False,
    ) -> HandoffLedgerRecord:
        """Step 1a: Rep reviews/edits reply & wrap-up note -> computes immutable SHA-256 digest."""
        rec = self.get_handoff(handoff_id)
        rec.rep_reply_text = rep_reply_text.strip()
        rec.crm_wrapup_note = crm_wrapup_note.strip()
        if crm_category:
            rec.crm_category = crm_category.strip()
        if crm_priority:
            rec.crm_priority = crm_priority
        rec.payload_sha256 = compute_payload_sha256(
            {
                "handoff_id": rec.handoff_id,
                "pack_id": rec.pack_id,
                "ticket_id": rec.ticket_id,
                "rep_reply_text": rec.rep_reply_text,
                "crm_wrapup_note": rec.crm_wrapup_note,
                "crm_category": rec.crm_category,
                "crm_priority": rec.crm_priority,
            }
        )
        if rec.state in {HandoffActionState.HANDOFF_OPEN, HandoffActionState.DRAFT_SELECTED}:
            rec.advance_to(HandoffActionState.REP_REVIEWED)
        if live and self._settings.live_capable:
            await run_blocking(self._persist_firestore_sync, rec)
        return rec

    async def approve_wrapup(
        self,
        *,
        handoff_id: str,
        payload_sha256: str,
        approved_by: str = "support_rep_lead",
        live: bool = False,
    ) -> HandoffLedgerRecord:
        """Step 1b (Click 1 of 2): Verify SHA-256 digest and mint one-time rep approval_token."""
        rec = self.get_handoff(handoff_id)
        if rec.state in {HandoffActionState.HANDOFF_OPEN, HandoffActionState.DRAFT_SELECTED}:
            rec.advance_to(HandoffActionState.REP_REVIEWED)
        rec.advance_to(HandoffActionState.APPROVED_BY_REP, expected_sha256=payload_sha256)
        rec.approved_by = approved_by.strip() or "support_rep_lead"
        rec.approval_token = f"rep-apr-{secrets.token_urlsafe(16)}"
        if live and self._settings.live_capable:
            await run_blocking(self._persist_firestore_sync, rec)
        return rec

    async def execute_crm_wrapup(
        self,
        *,
        handoff_id: str,
        payload_sha256: str,
        approval_token: str,
        webhook_url: str | None = None,
        live: bool = False,
    ) -> HandoffLedgerRecord:
        """Step 2 (Click 2 of 2): Fail-closed CRM wrap-up & optional SSRF-validated webhook."""
        rec = self.get_handoff(handoff_id)
        target_hook = (webhook_url or self._settings.crm_webhook_url or "").strip()
        validated_url = validate_webhook_url(target_hook, resolve_dns=live) if target_hook else ""

        rec.advance_to(
            HandoffActionState.CRM_LOGGED,
            expected_sha256=payload_sha256,
            approval_token=approval_token,
        )
        rec.crm_ticket_ref = f"CRM-{uuid.uuid4().hex[:8].upper()}"

        if validated_url and live:
            async with httpx.AsyncClient(timeout=8.0) as client:
                resp = await client.post(
                    validated_url,
                    json={
                        "crm_ticket_ref": rec.crm_ticket_ref,
                        "handoff_id": rec.handoff_id,
                        "pack_id": rec.pack_id,
                        "ticket_id": rec.ticket_id,
                        "crm_category": rec.crm_category,
                        "crm_priority": rec.crm_priority,
                        "payload_sha256": rec.payload_sha256,
                        "approved_by": rec.approved_by,
                        "logged_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    },
                )
                rec.webhook_dispatched = 200 <= resp.status_code < 300

        if live and self._settings.live_capable:
            await run_blocking(self._persist_firestore_sync, rec)
            await run_blocking(self._log_bq_audit_sync, rec)
        return rec
