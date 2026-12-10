"""Phase 1 Engine, Document Extraction, HITL Broker, SFT Flywheel, Replay & AST FinOps Tests."""

from __future__ import annotations

import ast
import asyncio
import json
from pathlib import Path

import pytest

from app.core.config import Settings
from app.core.models import BBoxSource, HITLDecisionState, PacketAdjudicationState, SFTFlywheelState
from app.core.ssrf_guard import SSRFViolationError
from app.core.stage_emitter import RecordingStageEmitter
from app.engines.docai_extractor import extract_pdf_with_pymupdf
from app.engines.hitl_broker import HITLDecisionBroker
from app.engines.policy_retriever import lookup_ledger_records, retrieve_policies_local
from app.engines.replay import ReplayStore, scrub_identifiers
from app.engines.sft_exporter import ActiveLearningSFTExporter
from app.packs.loader import PackRegistry

SOLUTION_ROOT = Path(__file__).resolve().parents[2]
BACKEND_APP_DIR = SOLUTION_ROOT / "backend" / "app"


def test_pymupdf_bbox_extraction_across_all_16_packets() -> None:
    settings = Settings()
    registry = PackRegistry(settings.packs_dir)
    for pack in registry.list_packs():
        for case in pack.cases:
            pdf_path = registry.resolve_asset_path(pack.pack_id, case.pdf_asset)
            ev = extract_pdf_with_pymupdf(
                pdf_path,
                case_id=case.case_id,
                pack_id=pack.pack_id,
                page_png_assets=case.page_png_assets,
                photo_asset=case.photo_asset,
                audio_transcript=case.audio_transcript,
            )
            assert ev.bbox_source == BBoxSource.PDF_TEXT_LAYER
            assert len(ev.bboxes) >= 3
            assert ev.extracted_text
            for box in ev.bboxes:
                assert 0.0 <= box.x1 < box.x2 <= 1.0
                assert 0.0 <= box.y1 < box.y2 <= 1.0
            if case.is_adversarial_injection:
                assert any(b.is_hidden_text for b in ev.bboxes)
                assert len(ev.hidden_text_blocks) >= 1
            else:
                assert not any(b.is_hidden_text for b in ev.bboxes)


def test_local_policy_rag_and_ledger_lookup() -> None:
    settings = Settings()
    registry = PackRegistry(settings.packs_dir)
    pack = registry.get_pack("healthcare_prior_auth")
    hits = retrieve_policies_local(pack, "Lumbar Spine MRI CPT 72148 6 weeks physical therapy prior authorization", top_k=5)
    assert len(hits) >= 4
    hit_ids = {h.chunk.chunk_id for h in hits}
    assert "PA-LUMBAR-MRI-01" in hit_ids
    assert "CMS-422-138" in hit_ids

    ledger = lookup_ledger_records(pack=pack, case_id="pa_c01", settings=settings)
    assert len(ledger) == 1
    assert ledger[0]["reference_code"] == "PA-2041"


def test_hitl_broker_ssrf_atomicity_and_sft_flywheel_end_to_end() -> None:
    settings = Settings(demo_mode="replay")
    sft = ActiveLearningSFTExporter(settings=settings)
    broker = HITLDecisionBroker(settings=settings, sft_exporter=sft)

    rec = broker.open_review(
        pack_id="customs_sft_factory",
        case_id="cus_c02",
        original_state=PacketAdjudicationState.HITL_REVIEW_REQUIRED,
        letter_draft="Hold for HTS split.",
    )
    edited = broker.save_analyst_edits(
        rec.decision_id,
        reviewer_disposition="CORRECT_AND_APPROVE",
        corrected_fields={"hts_primary": "8480.71.80", "assists_usd": 1850.0},
        reviewer_notes="Verified 19 CFR 152.103(b) mold assists.",
        add_to_sft_golden=True,
    )
    approved = broker.approve_decision(
        rec.decision_id,
        approved_by="customs_lead@enterprise.example",
        payload_sha256=edited.payload_sha256,
    )

    # SSRF failure MUST NOT mutate FSM state out of APPROVED_BY_REVIEWER
    with pytest.raises(SSRFViolationError):
        broker.finalize_decision(
            rec.decision_id,
            payload_sha256=approved.payload_sha256,
            approval_token=approved.approval_token,
            webhook_url="https://169.254.169.254/computeMetadata/v1/",
        )
    assert broker.get(rec.decision_id).state == HITLDecisionState.APPROVED_BY_REVIEWER

    # Clean finalization succeeds and appends to Active-Learning SFT Golden Corrections
    before_cnt = len(sft.list_corrections(pack_id="customs_sft_factory"))
    finalized, golden = broker.finalize_decision(
        rec.decision_id,
        payload_sha256=approved.payload_sha256,
        approval_token=approved.approval_token,
    )
    assert finalized.state == HITLDecisionState.DECISION_FINALIZED
    assert golden is not None
    assert len(sft.list_corrections(pack_id="customs_sft_factory")) == before_cnt + 1

    # Export Vertex AI SFT Golden JSONL & launch preview tuning job
    export_res = sft.export_golden_jsonl(pack_id="customs_sft_factory")
    assert export_res["example_count"] >= 3
    assert export_res["job"]["state"] == SFTFlywheelState.JSONL_EXPORTED.value
    first_line = json.loads(export_res["preview_lines"][0])
    assert first_line["contents"][0]["role"] == "user"
    assert first_line["contents"][1]["role"] == "model"

    launch_res = sft.launch_sft_tuning(job_id=export_res["job"]["job_id"])
    assert launch_res["job"]["state"] == SFTFlywheelState.TUNING_SUBMITTED.value
    assert len(launch_res["pareto_curve"]) == 5


def test_replay_fallback_and_identifier_scrubbing() -> None:
    sample_num = "9" * 12
    scrubbed = scrub_identifiers(
        {
            "res": f"projects/{sample_num}/locations/us/processors/abc",
            "uri": "gs://demo-proj-acc01-packet-adjudicator/sft_jsonl/a.jsonl",
        }
    )
    assert sample_num not in scrubbed["res"]
    assert "demo-proj" not in scrubbed["uri"]

    settings = Settings(demo_mode="replay")
    registry = PackRegistry(settings.packs_dir)
    store = ReplayStore(settings=settings, registry=registry)
    emitter = RecordingStageEmitter()

    # Verify all 16 cases execute cleanly offline in Replay fallback and match expected terminal state
    for pack in registry.list_packs():
        for case in pack.cases:
            res, _ = asyncio.run(
                store.replay_or_fallback(
                    pack_id=pack.pack_id,
                    case_id=case.case_id,
                    engine_id="adk_multimodal_adjudicator",
                    emitter=emitter,
                )
            )
            assert res.decision_state.value == case.expected_state, (
                f"{pack.pack_id}/{case.case_id}: expected {case.expected_state}, got {res.decision_state.value}"
            )
            assert len(res.bboxes) >= 3
            if case.case_id == "pa_c03":
                assert res.policy_gate.auto_denial_blocked is True


def test_ast_finops_labels_guardrail_on_all_gcp_sdk_calls() -> None:
    """AST static check: every BigQuery QueryJobConfig/LoadJobConfig and Vertex GenerateContentConfig sets labels=."""
    checked_calls = 0
    violations: list[str] = []

    target_files = list(BACKEND_APP_DIR.rglob("*.py")) + [SOLUTION_ROOT / "scripts" / "seed_data.py"]
    for py_file in target_files:
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            call_name = (
                func.attr
                if isinstance(func, ast.Attribute)
                else (func.id if isinstance(func, ast.Name) else "")
            )
            if call_name in {"QueryJobConfig", "LoadJobConfig", "GenerateContentConfig"}:
                checked_calls += 1
                kw_names = {kw.arg for kw in node.keywords if kw.arg is not None}
                has_kwargs_star = any(kw.arg is None for kw in node.keywords)
                if "labels" not in kw_names and not has_kwargs_star:
                    violations.append(f"{py_file.name}:{node.lineno} {call_name}() missing labels=")

    assert checked_calls >= 6
    assert violations == [], f"FinOps label violations: {violations}"
