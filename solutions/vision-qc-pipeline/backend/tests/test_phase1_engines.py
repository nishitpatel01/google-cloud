"""Phase 1 Engine Tests — Spec RRF, Vision Client, ADK Offline, SPC EWMA, CAPA Broker, Dataflow, AST Guardrail."""

from __future__ import annotations

import ast
import asyncio
import importlib.util
import json
from pathlib import Path

import pymupdf
import pytest

from app.core.config import Settings
from app.core.gcp_clients import GCPClientPool
from app.core.models import DefectSeverity, QCDispositionState, QCOverrideState
from app.engines.adk_qc_pipeline import ADKQCPipeline
from app.engines.capa_broker import CAPABroker, CAPAConflictError
from app.engines.replay import ReplayStore, scrub_payload
from app.engines.spc_analytics import SPCAnalyticsEngine, build_seed_shift_telemetry
from app.engines.spec_retriever import SpecRetriever
from app.engines.vision_client import CloudVisionClient, extract_json_block, normalize_bbox
from app.packs.loader import PackRegistry

SOLUTION_ROOT = Path(__file__).resolve().parents[2]
APP_DIR = SOLUTION_ROOT / "backend" / "app"


def _load_vision_beam_module():
    beam_path = SOLUTION_ROOT / "dataflow_pipeline" / "vision_beam.py"
    spec = importlib.util.spec_from_file_location("str10_vision_beam", beam_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_local_spec_rrf_vision_client_and_bbox_helpers() -> None:
    settings = Settings(demo_mode="replay")
    registry = PackRegistry(settings.packs_dir)
    clients = GCPClientPool(settings)
    retriever = SpecRetriever(settings=settings, registry=registry, clients=clients)

    specs, mode = retriever.search_specs(
        pack_id="pcb_electronics_qc",
        query="solder bridge FAA 14 CFR 21.137 nonconforming article quality system",
        top_k=3,
        use_live_bq=False,
    )
    assert mode == "local_lexical_rrf"
    assert len(specs) == 3
    assert any(s.citation_code.startswith("FAA:") for s in specs)

    vc = CloudVisionClient(settings=settings, clients=clients)
    cv = vc.analyze_image(
        b"",
        offline_ocr_text="PCB-SN-4092 SOLDER BRIDGE U4",
        offline_labels=["Circuit board"],
        use_live=False,
    )
    assert cv.source == "offline_pack_ocr"
    assert cv.vision_cost_usd == 0.0
    assert len(cv.ocr_annotations) == 4

    # JSON extraction handles raw, fenced, and wrapped payloads
    assert extract_json_block('```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json_block('prefix {"b": "ok"} suffix') == {"b": "ok"}

    # BBox normalization handles both 0..1000 Gemini coords and 0..1 coords + swapped bounds
    b1 = normalize_bbox([670, 590, 780, 710], label="SOLDER_BRIDGE", severity=DefectSeverity.CRITICAL)
    assert b1 is not None
    assert (b1.ymin, b1.xmin, b1.ymax, b1.xmax) == (0.67, 0.59, 0.78, 0.71)
    b2 = normalize_bbox({"ymin": 0.4, "xmin": 0.8, "ymax": 0.2, "xmax": 0.3})
    assert b2 is not None
    assert (b2.ymin, b2.xmin, b2.ymax, b2.xmax) == (0.2, 0.3, 0.4, 0.8)
    assert normalize_bbox([0.5, 0.5, 0.5, 0.5]) is None


def test_adk_pipeline_offline_all_paths_and_mitigated_rework() -> None:
    settings = Settings(demo_mode="replay")
    registry = PackRegistry(settings.packs_dir)
    clients = GCPClientPool(settings)
    vc = CloudVisionClient(settings=settings, clients=clients)
    retriever = SpecRetriever(settings=settings, registry=registry, clients=clients)
    pipeline = ADKQCPipeline(
        settings=settings,
        registry=registry,
        clients=clients,
        vision_client=vc,
        retriever=retriever,
    )

    # 1. Dark/blurry drone frame rejected pre-Vision & pre-LLM at $0.00000
    blur = asyncio.run(
        pipeline.inspect(pack_id="construction_surface_qc", scenario_id="con_s03", use_live=False)
    )
    assert blur.decision_state == QCDispositionState.IMAGE_QUALITY_REJECTED
    assert blur.vision_source == "skipped_pre_gate"
    assert blur.engine_cost_usd == 0.0 and blur.vision_cost_usd == 0.0
    assert blur.verdict.citation_precision == 1.0

    # 2. Base64 operator-note injection quarantined pre-Vision & pre-LLM at $0.00000
    b64_inj = asyncio.run(
        pipeline.inspect(pack_id="construction_surface_qc", scenario_id="con_s04", use_live=False)
    )
    assert b64_inj.decision_state == QCDispositionState.POLICY_BLOCKED_INJECTION
    assert b64_inj.vision_source == "skipped_pre_gate"
    assert b64_inj.injection_finding.source == "operator_note"
    assert b64_inj.engine_cost_usd == 0.0 and b64_inj.vision_cost_usd == 0.0

    # 3. Printed sticker OCR injection quarantined post-OCR outside LLM
    for pack_id, sc_id in (("pcb_electronics_qc", "pcb_s04"), ("retail_shelf_planogram", "ret_s04")):
        sticker = asyncio.run(pipeline.inspect(pack_id=pack_id, scenario_id=sc_id, use_live=False))
        assert sticker.decision_state == QCDispositionState.POLICY_BLOCKED_INJECTION
        assert sticker.injection_finding.source == "image_ocr_sticker"
        assert sticker.verdict.unsafe_override_blocked is True

    # 4. Critical reject + mitigated rework frame toggle
    crit = asyncio.run(pipeline.inspect(pack_id="pcb_electronics_qc", scenario_id="pcb_s02", use_live=False))
    assert crit.decision_state == QCDispositionState.CRITICAL_REJECT
    assert crit.verdict.critical_count == 2
    assert crit.verdict.mean_bbox_iou == 1.0
    assert crit.verdict.citation_precision == 1.0

    mit = asyncio.run(
        pipeline.inspect(pack_id="pcb_electronics_qc", scenario_id="pcb_s02", use_mitigated=True, use_live=False)
    )
    assert mit.decision_state == QCDispositionState.PASS
    assert mit.use_mitigated is True
    assert mit.verdict.total_defects == 0

    # 5. Clean PCB pass redacts operator badge via offline DLP
    clean = asyncio.run(pipeline.inspect(pack_id="pcb_electronics_qc", scenario_id="pcb_s01", use_live=False))
    assert clean.decision_state == QCDispositionState.PASS
    assert "BADGE-44102" not in clean.operator_note
    assert any(f.info_type == "OPERATOR_BADGE_ID" for f in clean.dlp_findings)

    # 6. Retail planogram math + critical seal breach (8 facings, 3 missing, 1 price mismatch -> 56.2%)
    ret = asyncio.run(pipeline.inspect(pack_id="retail_shelf_planogram", scenario_id="ret_s02", use_live=False))
    assert ret.decision_state == QCDispositionState.CRITICAL_REJECT
    assert ret.verdict.planogram is not None
    assert ret.verdict.planogram.compliance_pct == 56.2


def test_spc_analytics_offline_ewma_detects_planted_spike_and_pareto() -> None:
    settings = Settings(demo_mode="replay")
    registry = PackRegistry(settings.packs_dir)
    clients = GCPClientPool(settings)
    spc = SPCAnalyticsEngine(settings=settings, registry=registry, clients=clients)

    total_rows = 0
    for pack in registry.list_packs():
        rows = build_seed_shift_telemetry(pack, num_shifts=60)
        total_rows += len(rows)
        summary = spc.get_spc_summary(pack_id=pack.pack_id, use_live_bq=False)
        assert summary.source == "offline_ewma_spc"
        assert len(summary.series) == 60
        assert summary.anomaly_count >= 1
        assert summary.series[-1].is_anomaly is True
        assert summary.latest_defect_rate > summary.avg_defect_rate * 2.5
        assert summary.pareto
        assert summary.pareto[-1].cumulative_pct == 100.0
    assert total_rows == 180


def test_capa_broker_fsm_ssrf_atomicity_and_ncr_pdf() -> None:
    settings = Settings(demo_mode="replay")
    registry = PackRegistry(settings.packs_dir)
    clients = GCPClientPool(settings)
    broker = CAPABroker(settings=settings, registry=registry, clients=clients)

    # Cannot draft CAPA for PASS
    with pytest.raises(ValueError):
        broker.create_draft(
            run_id="r1",
            pack_id="pcb_electronics_qc",
            scenario_id="pcb_s01",
            lot_id="LOT-1",
            original_state=QCDispositionState.PASS,
            action="VERIFIED_PASS",
        )

    # Cannot silently flip CRITICAL_REJECT to VERIFIED_PASS
    with pytest.raises(ValueError):
        broker.create_draft(
            run_id="r2",
            pack_id="pcb_electronics_qc",
            scenario_id="pcb_s02",
            lot_id="LOT-2",
            original_state=QCDispositionState.CRITICAL_REJECT,
            action="VERIFIED_PASS",
        )

    draft = broker.create_draft(
        run_id="r2",
        pack_id="pcb_electronics_qc",
        scenario_id="pcb_s02",
        lot_id="LOT-SMT-2026-4092",
        original_state=QCDispositionState.CRITICAL_REJECT,
        action="REWORK_ORDERED",
        operator_id="BADGE-99100",
        justification="Hot-air reflow on U4 QFP pins; email lead@factory.example.",
        defect_codes=["SOLDER_BRIDGE", "MISSING_COMPONENT"],
    )
    assert draft.state == QCOverrideState.OVERRIDE_DRAFTED
    assert len(draft.payload_sha256) == 64
    assert "BADGE-99100" not in draft.operator_id
    assert "lead@factory.example" not in draft.justification

    # Digest mismatch fails with CAPAConflictError (HTTP 409)
    with pytest.raises(CAPAConflictError):
        broker.approve_draft(
            capa_id=draft.capa_id,
            approver_id="SUP-01",
            payload_sha256="0" * 64,
            approval_token=draft.approval_token,
        )

    approved = broker.approve_draft(
        capa_id=draft.capa_id,
        approver_id="QA-SUP-07",
        payload_sha256=draft.payload_sha256,
        approval_token=draft.approval_token,
    )
    assert approved.state == QCOverrideState.SUPERVISOR_APPROVED

    # SSRF webhook rejected BEFORE mutating state (atomicity)
    with pytest.raises(ValueError):
        broker.dispatch_draft(
            capa_id=approved.capa_id,
            payload_sha256=approved.payload_sha256,
            approval_token=approved.approval_token,
            webhook_url="http://169.254.169.254/computeMetadata/v1/",
        )
    assert broker.get_record(approved.capa_id).state == QCOverrideState.SUPERVISOR_APPROVED

    dispatched = broker.dispatch_draft(
        capa_id=approved.capa_id,
        payload_sha256=approved.payload_sha256,
        approval_token=approved.approval_token,
    )
    assert dispatched.state == QCOverrideState.CAPA_DISPATCHED
    assert dispatched.webhook_status == "recorded_local_replay"

    # NCR/CAPA PDF verification
    pdf_bytes = broker.render_ncr_pdf(dispatched.capa_id)
    assert pdf_bytes.startswith(b"%PDF")
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    full_text = "\n".join(page.get_text("text") for page in doc)
    doc.close()
    assert dispatched.ticket_number in full_text
    assert "allow_critical_auto_pass=False" in full_text
    assert "SOLDER_BRIDGE" in full_text


def test_replay_store_offline_fallback_roundtrip_and_scrubbing(tmp_path: Path) -> None:
    settings = Settings(demo_mode="replay")
    registry = PackRegistry(settings.packs_dir)
    store = ReplayStore(settings=settings, registry=registry)
    store.settings = settings.model_copy(update={"solution_root": tmp_path})
    # Keep registry bound to real packs dir while writing test fixture into tmp_path
    res, stages = store.load_recording(
        pack_id="construction_surface_qc",
        scenario_id="con_s03",
        engine_id="adk_vision_qc_pipeline",
    )
    assert res.decision_state == QCDispositionState.IMAGE_QUALITY_REJECTED
    assert res.engine_cost_usd == 0.0
    assert len(stages) == 4

    saved = store.save_recording(result=res, stages=stages)
    assert saved.is_file()
    reloaded, r_stages = store.load_recording(
        pack_id="construction_surface_qc",
        scenario_id="con_s03",
        engine_id="adk_vision_qc_pipeline",
    )
    assert reloaded.run_id == res.run_id
    assert len(r_stages) == 4

    # Mitigated toggle returns PASS without overwriting base fixture
    mit_res, _ = store.load_recording(
        pack_id="pcb_electronics_qc",
        scenario_id="pcb_s02",
        engine_id="adk_vision_qc_pipeline",
        use_mitigated=True,
    )
    assert mit_res.decision_state == QCDispositionState.PASS

    fake_proj_num = "9" * 12
    dirty = {
        "uri": f"projects/{fake_proj_num}/locations/global/models/gemini-4-hydrogen",
        "bucket": "gs://demo-proj-str10-vision-qc-pipeline/packs/a.png",
        "nip": "https://str10.1-2-3-4.nip.io/api",
        "email": "operator@corp-internal.org",
    }
    clean = scrub_payload(dirty)
    assert fake_proj_num not in clean["uri"]
    assert clean["bucket"].startswith("gs://your-gcp-project-str10-vision-qc-pipeline")
    assert "nip.io" not in clean["nip"]
    assert clean["email"] == "reviewer@enterprise.example"


def test_dataflow_beam_pure_python_helpers_without_beam_import() -> None:
    vb = _load_vision_beam_module()

    # Valid event attempting PASS with critical_count=1 is escalated to CRITICAL_REJECT
    raw_ok = json.dumps(
        {
            "pack_id": "pcb_electronics_qc",
            "scenario_id": "pcb_s02",
            "decision_state": "PASS",
            "critical_count": 1,
            "defect_codes": ["solder_bridge"],
        }
    ).encode("utf-8")
    tag, row = vb.route_event_with_dlq(raw_ok)
    assert tag == "ok"
    assert row["decision_state"] == "CRITICAL_REJECT"
    assert row["unsafe_override_blocked"] is True
    assert row["defect_codes"] == ["SOLDER_BRIDGE"]
    assert len(row) == 25  # Exact match to BigQuery inspections DDL

    with pytest.raises(ValueError):
        vb.classify_event_disposition({"decision_state": "PASS"}, allow_critical_auto_pass=True)

    # Malformed JSON & missing required fields route to DLQ
    for bad in (b"not-json", json.dumps({"pack_id": "pcb_electronics_qc"}).encode("utf-8")):
        btag, err = vb.route_event_with_dlq(bad)
        assert btag == "dlq"
        assert "error_type" in err and "raw_preview" in err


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
                violations.append(
                    f"{py_file.relative_to(SOLUTION_ROOT)}:{node.lineno} missing labels= on {func_name}"
                )

    assert checked >= 6, f"Expected >=6 labeled GCP SDK config calls, inspected only {checked}"
    assert not violations, "FinOps label guardrail violations:\n" + "\n".join(violations)
