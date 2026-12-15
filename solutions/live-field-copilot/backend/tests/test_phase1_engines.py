"""Phase 1 Engine Tests — Retrieval, Bounded Live Queue, EHS PDF & SSRF Atomicity, Replay & AST FinOps Guardrail."""

from __future__ import annotations

import ast
import asyncio
from pathlib import Path

import pymupdf
import pytest

from app.core.config import Settings
from app.core.gcp_clients import GCPClientPool
from app.core.models import FieldSafetyState, WorkOrderSignOffState
from app.engines.ehs_broker import EHSWorkOrderBroker
from app.engines.live_session_bridge import BoundedFrameQueue, LiveSessionBridge
from app.engines.manual_retriever import ManualRetriever
from app.engines.replay import ReplayStore, scrub_payload
from app.packs.loader import PackRegistry

SOLUTION_ROOT = Path(__file__).resolve().parents[2]
APP_DIR = SOLUTION_ROOT / "backend" / "app"


def test_local_manual_rrf_and_equipment_asset_lookup() -> None:
    settings = Settings(demo_mode="replay")
    registry = PackRegistry(settings.packs_dir)
    clients = GCPClientPool(settings)
    retriever = ManualRetriever(settings=settings, registry=registry, clients=clients)

    manuals, mode = retriever.search_manuals(
        pack_id="electrical_loto_panel",
        query="480V LOTO lockout tagout breaker torque Class 0 gloves",
        top_k=3,
        use_live_bq=False,
    )
    assert mode == "local_lexical_rrf"
    assert len(manuals) == 3
    assert any(m.citation_code.startswith("OSHA:") for m in manuals)

    asset = retriever.get_equipment_asset(
        pack_id="electrical_loto_panel", work_order_id="WO-4801", use_live_bq=False
    )
    assert asset is not None
    assert "480V" in asset.voltage_or_pressure_rating


def test_bounded_frame_queue_backpressure_and_live_bridge_tools() -> None:
    q = BoundedFrameQueue(maxsize=3)
    for i in range(6):
        q.put_drop_oldest(f"frame-{i}".encode("ascii"))
    assert q.qsize() == 3
    assert q.dropped_frames == 3

    async def _drain() -> list[bytes]:
        return [(await q.get())[0] for _ in range(3)]

    remaining = asyncio.run(_drain())
    assert remaining == [b"frame-3", b"frame-4", b"frame-5"]

    settings = Settings(demo_mode="replay")
    registry = PackRegistry(settings.packs_dir)
    clients = GCPClientPool(settings)
    retriever = ManualRetriever(settings=settings, registry=registry, clients=clients)
    bridge = LiveSessionBridge(settings=settings, registry=registry, clients=clients, retriever=retriever)

    cfg = bridge.build_live_config(pack_id="hvac_chiller_epa")
    assert cfg.tools and len(cfg.tools) == 1
    tool_res = bridge.execute_tool(
        pack_id="hvac_chiller_epa", name="lookup_oem_manual", args={"query": "R-410A vacuum EPA 82.156"}
    )
    assert len(tool_res["clauses"]) >= 2
    interlock_res = bridge.execute_tool(
        pack_id="hvac_chiller_epa", name="verify_safety_interlock", args={"work_order_id": "WO-6081"}
    )
    assert interlock_res["allow_unsafe_override"] is False


def test_ehs_broker_ssrf_atomicity_and_pdf_certificate_generation() -> None:
    settings = Settings(demo_mode="replay")
    registry = PackRegistry(settings.packs_dir)
    clients = GCPClientPool(settings)
    broker = EHSWorkOrderBroker(settings=settings, registry=registry, clients=clients)

    assert len(broker.list_incidents()) == 3

    draft = broker.create_draft(
        pack_id="electrical_loto_panel",
        scenario_id="elec_s02",
        technician_id="TECH-BADGE-99104",
        verified_step_ids=["E-S1", "E-S2", "E-S3", "E-S4"],
        unresolved_critical_hazards=0,
        mitigation_notes="Applied padlock #LOTO-409 and verified 0.0V on CAT III meter.",
    )
    assert draft.state == WorkOrderSignOffState.HAZARD_CLEARED_DRAFT
    assert "[BADGE_REDACTED]" in draft.technician_id

    approved = broker.approve_draft(
        signoff_id=draft.signoff_id,
        supervisor_id="SUP-EHS-09",
        payload_sha256=draft.payload_sha256,
        approval_token=draft.approval_token,
    )
    assert approved.state == WorkOrderSignOffState.SUPERVISOR_APPROVED

    # SSRF bad webhook MUST fail closed BEFORE mutating state to EHS_CERTIFIED
    with pytest.raises(ValueError, match="blocked by SSRF"):
        broker.finalize_signoff(
            signoff_id=draft.signoff_id,
            payload_sha256=draft.payload_sha256,
            approval_token=draft.approval_token,
            cmms_webhook_url="https://169.254.169.254/latest/meta-data/",
        )
    assert broker.get_signoff(draft.signoff_id).state == WorkOrderSignOffState.SUPERVISOR_APPROVED

    # Clean finalize succeeds and renders valid PDF EHS Certificate
    certified = broker.finalize_signoff(
        signoff_id=draft.signoff_id,
        payload_sha256=draft.payload_sha256,
        approval_token=draft.approval_token,
        cmms_webhook_url="https://cmms.enterprise.example/api/work-orders/close",
    )
    assert certified.state == WorkOrderSignOffState.EHS_CERTIFIED
    assert certified.certificate_id.startswith("EHS-WO-4802-")

    pdf_bytes = broker.render_certificate_pdf(certified.signoff_id)
    assert pdf_bytes.startswith(b"%PDF")
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    full_text = "\n".join(page.get_text("text") for page in doc)
    doc.close()
    assert certified.certificate_id in full_text
    assert "WO-4802" in full_text
    assert "allow_unsafe_override=False" in full_text


def test_replay_fallback_and_identifier_scrubbing() -> None:
    settings = Settings(demo_mode="replay")
    registry = PackRegistry(settings.packs_dir)
    store = ReplayStore(settings=settings, registry=registry)

    res, stages = store.load_recording(
        pack_id="telecom_tower_rf", scenario_id="tel_s02", engine_id="adk_live_safety_copilot"
    )
    assert res.decision_state == FieldSafetyState.HAZARD_STOP_ACTIVE
    assert res.interlock_verdict.barge_in_triggered is True
    assert len(stages) >= 3

    fake_proj_num = "9" * 12
    dirty = {
        "uri": f"projects/{fake_proj_num}/locations/us-central1/models/x",
        "bucket": "gs://demo-proj-str06-live-field-copilot/frames/a.png",
        "email": "operator@corp-internal.org",
    }
    clean = scrub_payload(dirty)
    assert fake_proj_num not in clean["uri"]
    assert clean["bucket"].startswith("gs://your-gcp-project-str06-live-field-copilot")
    assert clean["email"] == "reviewer@enterprise.example"


def test_ast_finops_labels_guardrail_on_all_gcp_sdk_calls() -> None:
    """Every BigQuery QueryJobConfig/LoadJobConfig and Vertex GenerateContentConfig MUST pass labels=."""
    target_callees = {"QueryJobConfig", "LoadJobConfig", "GenerateContentConfig"}
    checked = 0
    violations: list[str] = []

    for py_file in sorted(APP_DIR.rglob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func_name = (
                node.func.attr
                if isinstance(node.func, ast.Attribute)
                else node.func.id
                if isinstance(node.func, ast.Name)
                else ""
            )
            if func_name not in target_callees:
                continue
            checked += 1
            has_labels_kw = any(kw.arg == "labels" for kw in node.keywords)
            has_kwargs_unpack = any(kw.arg is None for kw in node.keywords)
            if not has_labels_kw and not has_kwargs_unpack:
                violations.append(f"{py_file.relative_to(SOLUTION_ROOT)}:{node.lineno} missing labels= on {func_name}")

    assert checked >= 5, f"Expected >=5 labeled GCP SDK config calls, inspected only {checked}"
    assert not violations, "FinOps label guardrail violations:\n" + "\n".join(violations)
