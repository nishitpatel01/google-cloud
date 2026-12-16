"""Firestore Two-Click SHA-256 Dispatch Publish Broker, Run Ledger & Driver Route Manifest PDF."""

from __future__ import annotations

import logging
import uuid

import httpx
import pymupdf

from app.core.config import Settings
from app.core.dlp_guard import scrub_text_offline
from app.core.gcp_clients import GCPClientPool
from app.core.models import (
    DispatchPlanState,
    DispatchPublishRecord,
    DispatchRunSummary,
    VehicleRoutePlan,
    format_min_hhmm,
)
from app.core.ssrf_guard import validate_dispatch_webhook_url
from app.packs.loader import PackRegistry

logger = logging.getLogger(__name__)


def seed_baseline_run_summaries() -> list[DispatchRunSummary]:
    return [
        DispatchRunSummary(
            run_id="run_seed_hh01",
            pack_id="home_health_austin",
            scenario_id="hh_s01",
            engine_id="adk_maps_fleet_optimizer",
            decision_state=DispatchPlanState.DISPATCH_OPTIMIZED_FEASIBLE,
            total_miles=39.73,
            miles_saved=24.14,
            violation_count=0,
            citation_precision=1.0,
            summary="Balanced 8 Austin home-health visits across 4 clinicians; saved 24.14 mi (37.8%) with zero CMS 42 CFR 484 violations.",
        ),
        DispatchRunSummary(
            run_id="run_seed_lm01",
            pack_id="last_mile_chicago",
            scenario_id="lm_s03",
            engine_id="adk_maps_fleet_optimizer",
            decision_state=DispatchPlanState.FEASIBILITY_HOLD_CONFLICT,
            total_miles=0.0,
            miles_saved=0.0,
            violation_count=2,
            citation_precision=1.0,
            summary="Held 950 kg urgent Evanston pallet: EV-CHI-01 at 650/660 min FMCSA 49 CFR 395.3 drive cap and 800 kg GVWR limit.",
        ),
        DispatchRunSummary(
            run_id="run_seed_pf01",
            pack_id="pharma_field_boston",
            scenario_id="pf_s01",
            engine_id="adk_maps_fleet_optimizer",
            decision_state=DispatchPlanState.DISPATCH_OPTIMIZED_FEASIBLE,
            total_miles=32.39,
            miles_saved=17.40,
            violation_count=0,
            citation_precision=1.0,
            summary="Optimized 8 Greater Boston detailing visits across 4 reps; saved 17.40 mi (34.9%) with full FDA 21 CFR 203.30 PDMA compliance.",
        ),
    ]


class DispatchPublishBroker:
    """Persists two-click SHA-256 dispatch publish records & run summaries in Firestore (or memory)."""

    def __init__(self, *, settings: Settings, registry: PackRegistry, clients: GCPClientPool) -> None:
        self.settings = settings
        self.registry = registry
        self.clients = clients
        self._records: dict[str, DispatchPublishRecord] = {}
        self._routes_cache: dict[str, list[VehicleRoutePlan]] = {}
        self._runs: list[DispatchRunSummary] = seed_baseline_run_summaries()

    def _use_firestore(self) -> bool:
        return self.settings.demo_mode == "live" and self.settings.live_capable

    def record_run(self, summary: DispatchRunSummary) -> DispatchRunSummary:
        scrubbed, _ = scrub_text_offline(summary.summary)
        clean = summary.model_copy(update={"summary": scrubbed})
        self._runs = [r for r in self._runs if r.run_id != clean.run_id]
        self._runs.insert(0, clean)
        if self._use_firestore():
            try:
                self.clients.firestore().collection("dispatch_runs").document(clean.run_id).set(clean.model_dump())
            except Exception as exc:
                logger.warning("Firestore dispatch_runs write failed (kept in memory): %s", exc)
        return clean

    def list_runs(self, *, pack_id: str | None = None) -> list[DispatchRunSummary]:
        items = list(self._runs)
        if self._use_firestore():
            try:
                docs = self.clients.firestore().collection("dispatch_runs").limit(60).stream()
                seen = {r.run_id for r in items}
                for d in docs:
                    try:
                        rec = DispatchRunSummary.model_validate(d.to_dict() or {})
                        if rec.run_id not in seen:
                            items.append(rec)
                            seen.add(rec.run_id)
                    except Exception:
                        continue
            except Exception as exc:
                logger.warning("Firestore dispatch_runs read failed, returning local cache: %s", exc)
        if pack_id:
            items = [r for r in items if r.pack_id == pack_id]
        items.sort(key=lambda r: r.created_at, reverse=True)
        return items

    def list_records(self, *, pack_id: str | None = None) -> list[DispatchPublishRecord]:
        items = list(self._records.values())
        if pack_id:
            items = [r for r in items if r.pack_id == pack_id]
        items.sort(key=lambda r: r.updated_at, reverse=True)
        return items

    def get_record(self, publish_id: str) -> DispatchPublishRecord:
        if publish_id in self._records:
            return self._records[publish_id]
        if self._use_firestore():
            try:
                doc = self.clients.firestore().collection("dispatch_manifests").document(publish_id).get()
                if doc.exists:
                    rec = DispatchPublishRecord.model_validate(doc.to_dict() or {})
                    self._records[publish_id] = rec
                    return rec
            except Exception as exc:
                logger.warning("Firestore dispatch_manifests lookup failed: %s", exc)
        raise KeyError(f"Unknown dispatch publish record: {publish_id!r}")

    def create_draft(
        self,
        *,
        run_id: str,
        pack_id: str,
        scenario_id: str,
        dispatcher_id: str,
        routes: list[VehicleRoutePlan],
        violation_count: int,
        dispatcher_notes: str = "",
    ) -> DispatchPublishRecord:
        self.registry.get_pack(pack_id)
        clean_notes, _ = scrub_text_offline(dispatcher_notes)
        clean_disp, _ = scrub_text_offline(dispatcher_id)
        assignments = {r.vehicle_id: [s.stop_id for s in r.stops] for r in routes if r.stops}
        total_miles = round(sum(r.total_miles for r in routes), 2)

        rec = DispatchPublishRecord(
            publish_id=f"dsp_{uuid.uuid4().hex[:10]}",
            run_id=run_id,
            pack_id=pack_id,
            scenario_id=scenario_id,
            dispatcher_id=clean_disp or "DISP-OPS-01",
        )
        rec.draft_plan(
            route_assignments=assignments,
            total_miles=total_miles,
            violation_count=violation_count,
            dispatcher_notes=clean_notes,
        )
        self._routes_cache[rec.publish_id] = list(routes)
        self._persist_record(rec)
        return rec

    def approve_draft(
        self,
        *,
        publish_id: str,
        approver_id: str,
        payload_sha256: str,
        approval_token: str,
    ) -> DispatchPublishRecord:
        rec = self.get_record(publish_id)
        clean_approver, _ = scrub_text_offline(approver_id)
        rec.approve_plan(
            approver_id=clean_approver or "DISP-LEAD-01",
            expected_payload_sha256=payload_sha256,
            approval_token=approval_token,
        )
        self._persist_record(rec)
        return rec

    def publish_draft(
        self,
        *,
        publish_id: str,
        payload_sha256: str,
        approval_token: str,
        webhook_url: str = "",
    ) -> DispatchPublishRecord:
        # Pre-mutation SSRF validation: fail closed BEFORE mutating Firestore or FSM state.
        validated_webhook = validate_dispatch_webhook_url(
            webhook_url or self.settings.dispatch_webhook_url,
            resolve_dns=False,
        )
        rec = self.get_record(publish_id)
        status = "recorded_in_firestore" if self._use_firestore() else "recorded_local_replay"

        rec.publish_plan(
            expected_payload_sha256=payload_sha256,
            approval_token=approval_token,
            webhook_dispatch_status=status,
        )
        rec.webhook_url = validated_webhook

        if validated_webhook and self._use_firestore():
            try:
                with httpx.Client(timeout=8.0, follow_redirects=False) as hc:
                    r = hc.post(
                        validated_webhook,
                        json={
                            "manifest_id": rec.manifest_id,
                            "pack_id": rec.pack_id,
                            "scenario_id": rec.scenario_id,
                            "payload_sha256": rec.payload_sha256,
                            "approver_id": rec.approver_id,
                            "total_stops_assigned": rec.total_stops_assigned,
                            "total_miles": rec.total_miles,
                        },
                    )
                    rec.webhook_dispatch_status = f"webhook_http_{r.status_code}"
            except Exception as exc:
                rec.webhook_dispatch_status = f"webhook_queued_retry:{type(exc).__name__}"

        self._persist_record(rec)
        return rec

    def _persist_record(self, rec: DispatchPublishRecord) -> None:
        self._records[rec.publish_id] = rec
        if self._use_firestore():
            try:
                self.clients.firestore().collection("dispatch_manifests").document(rec.publish_id).set(
                    rec.model_dump()
                )
            except Exception as exc:
                logger.warning("Firestore dispatch_manifests write failed (kept in memory): %s", exc)

    def render_manifest_pdf(self, publish_id: str) -> bytes:
        """Render a printable Driver Route & Compliance Manifest PDF using PyMuPDF (wrapped textboxes)."""
        rec = self.get_record(publish_id)
        pack = self.registry.get_pack(rec.pack_id)
        routes = self._routes_cache.get(publish_id, [])

        doc = pymupdf.open()
        page = doc.new_page(width=612, height=792)

        # Header banner
        page.draw_rect(pymupdf.Rect(36, 36, 576, 112), color=(0.18, 0.34, 0.28), fill=(0.18, 0.34, 0.28))
        page.insert_text((50, 68), "DRIVER ROUTE & COMPLIANCE DISPATCH MANIFEST", fontsize=14, color=(1, 1, 1))
        page.insert_text(
            (50, 92),
            f"Google Cloud Grounded Fleet Optimizer (STR-07) · {pack.title}",
            fontsize=10,
            color=(0.88, 0.94, 0.90),
        )

        meta_rows = [
            ("Manifest ID", rec.manifest_id or "PENDING_PUBLISH"),
            ("Publish State", rec.state.value),
            ("Scenario / Run", f"{rec.scenario_id} ({rec.run_id})"),
            ("Metro & Industry", f"{pack.metro_area} · {pack.industry}"),
            ("Dispatcher", rec.dispatcher_id),
            ("Approver", rec.approver_id or "Pending Two-Click Approval"),
            ("Assigned Stops / Miles", f"{rec.total_stops_assigned} stop(s) · {rec.total_miles:.2f} mi"),
            ("Constraint Violations", f"{rec.violation_count} (allow_constraint_violation=False)"),
            ("Payload SHA-256", rec.payload_sha256),
            ("Webhook Status", rec.webhook_dispatch_status),
            ("Updated (UTC)", rec.updated_at),
        ]
        y = 132.0
        for label, value in meta_rows:
            page.insert_text((44, y + 12), f"{label}:", fontsize=9.5, color=(0.35, 0.24, 0.16))
            page.insert_textbox(
                pymupdf.Rect(190, y, 568, y + 22),
                str(value),
                fontsize=9.5,
                color=(0.12, 0.14, 0.17),
            )
            page.draw_line((44, y + 20), (568, y + 20), color=(0.88, 0.86, 0.82), width=0.5)
            y += 24.0

        y += 8.0
        if rec.dispatcher_notes:
            page.insert_textbox(
                pymupdf.Rect(44, y, 568, y + 32),
                f"Dispatcher Notes: {rec.dispatcher_notes}",
                fontsize=9,
                color=(0.20, 0.22, 0.25),
            )
            y += 36.0

        page.insert_text((44, y + 10), "Route Assignments", fontsize=11, color=(0.18, 0.34, 0.28))
        y += 18.0

        if routes:
            for r in routes:
                if not r.stops:
                    continue
                if y > 700:
                    page = doc.new_page(width=612, height=792)
                    y = 48.0
                header = (
                    f"{r.vehicle_id} — {r.vehicle_name} ({r.role}) | "
                    f"{len(r.stops)} stop(s), {r.total_miles:.1f} mi, {r.total_drive_min:.0f} min drive, "
                    f"break {r.total_break_min} min, load {r.total_load_kg:.1f}/{r.capacity_kg:.0f} kg"
                )
                page.draw_rect(pymupdf.Rect(44, y, 568, y + 20), color=(0.93, 0.91, 0.87), fill=(0.93, 0.91, 0.87))
                page.insert_textbox(pymupdf.Rect(50, y + 4, 562, y + 19), header, fontsize=8.5, color=(0.16, 0.14, 0.12))
                y += 24.0
                for idx, leg in enumerate(r.stops, start=1):
                    line = (
                        f"{idx}. [{leg.stop_id}] {leg.location_name} — "
                        f"Arr {format_min_hhmm(leg.arrival_min)} · Svc {format_min_hhmm(leg.service_start_min)}–{format_min_hhmm(leg.service_end_min)} · "
                        f"Win {format_min_hhmm(leg.window_open_min)}–{format_min_hhmm(leg.window_close_min)} "
                        f"({leg.drive_miles_from_prev:.1f} mi / {leg.drive_min_from_prev:.0f}m)"
                    )
                    page.insert_textbox(pymupdf.Rect(54, y, 564, y + 18), line, fontsize=8.0, color=(0.15, 0.16, 0.18))
                    y += 16.0
                y += 8.0
        else:
            for vid, sids in sorted(rec.route_assignments.items()):
                page.insert_textbox(
                    pymupdf.Rect(50, y, 564, y + 18),
                    f"{vid}: {', '.join(sids)}",
                    fontsize=9,
                    color=(0.15, 0.16, 0.18),
                )
                y += 18.0

        page.insert_text(
            (44, 764),
            "Audit Guarantee: allow_constraint_violation=False enforced deterministically outside the LLM. Map data © Google.",
            fontsize=8,
            color=(0.24, 0.40, 0.32),
        )
        pdf_bytes = doc.tobytes()
        doc.close()
        return pdf_bytes
