"""Phase 1 unit tests: AST FinOps label guardrail, Hybrid KB, HandoffBroker FSM, Coach, Replay, StageEmitter."""

from __future__ import annotations

import ast
import asyncio
from pathlib import Path

import pytest

from app.core.config import Settings
from app.core.gcp_clients import GCPClientPool
from app.core.models import (
    CoachSessionState,
    HandoffActionState,
    KBChunk,
    RepAssistBrief,
    SupportResult,
    SupportRoutingState,
    compute_payload_sha256,
)
from app.core.stage_emitter import RecordingStageEmitter
from app.engines.adaptive_coach_agent import AdaptiveCoachEngine
from app.engines.handoff_broker import HandoffBroker
from app.engines.kb_retriever import HybridKBRetriever, retrieve_offline_lexical
from app.engines.replay import (
    list_all_recordings,
    load_recording,
    save_recording,
    scrub_identifiers,
)
from app.engines.vision_triage import extract_json_object, thinking_config_for
from app.packs.loader import PackRegistry

BACKEND_APP_DIR = Path(__file__).resolve().parents[1] / "app"
PACKS_DIR = Path(__file__).resolve().parents[2] / "packs"


def test_ast_finops_labels_guardrail() -> None:
    """Every BigQuery QueryJobConfig/LoadJobConfig and Vertex GenerateContentConfig MUST pass labels=."""
    guarded_calls = {"QueryJobConfig", "LoadJobConfig", "GenerateContentConfig"}
    violations: list[str] = []
    found_calls = 0

    for py_file in sorted(BACKEND_APP_DIR.rglob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func_name = ""
            if isinstance(node.func, ast.Name):
                func_name = node.func.id
            elif isinstance(node.func, ast.Attribute):
                func_name = node.func.attr
            if func_name not in guarded_calls:
                continue
            found_calls += 1
            kw_names = {kw.arg for kw in node.keywords if kw.arg}
            if "labels" not in kw_names:
                rel = py_file.relative_to(BACKEND_APP_DIR.parent)
                violations.append(f"{rel}:{node.lineno} {func_name}(...) missing labels=")

    assert found_calls >= 6, f"Expected >=6 guarded GCP SDK calls, found {found_calls}"
    assert not violations, "Unlabeled GCP SDK calls detected:\n" + "\n".join(violations)


def test_offline_hybrid_retriever_all_packs_and_byo_chunks() -> None:
    registry = PackRegistry(PACKS_DIR)
    settings = Settings(demo_mode="replay", gcp_project_id="")
    retriever = HybridKBRetriever(settings, GCPClientPool(settings))

    saas = registry.get_pack("saas_tech_support")
    saas_hits, tag = asyncio.run(
        retriever.retrieve(
            pack=saas,
            query="403 Forbidden User system:serviceaccount cannot list pods RBAC RoleBinding",
            top_k=5,
            live=False,
        )
    )
    assert tag == "offline_lexical_rrf"
    assert len(saas_hits) == 5
    assert "SAAS-K8S-RBAC-02" in [c.chunk_id for c in saas_hits]

    tel = registry.get_pack("telecom_device_vision")
    tel_hits = retrieve_offline_lexical(
        tel,
        "GW-AX6000-PRO WAN LED blinking amber DHCP discover lease timeout",
        top_k=5,
    )
    assert "TEL-HW-LED-SOP" in [c.chunk_id for c in tel_hits]

    reg = registry.get_pack("regulated_sop_coach")
    byo_chunk = KBChunk(
        chunk_id="BYO-CUSTOM-SOP-01",
        pack_id="regulated_sop_coach",
        doc_title="Custom Escalation Addendum",
        section="Section 9.9",
        source_name="Customer Upload",
        topic="custom_policy",
        content="All quantum widget warranty claims require form QW-99 signed by regional QA.",
        keywords=["quantum", "widget", "qw-99", "warranty"],
        data_origin="BYO_UPLOAD",
    )
    reg_hits, _ = asyncio.run(
        retriever.retrieve(
            pack=reg,
            query="quantum widget warranty form qw-99",
            top_k=3,
            live=False,
            extra_chunks=[byo_chunk],
        )
    )
    assert reg_hits[0].chunk_id == "BYO-CUSTOM-SOP-01"


def test_handoff_broker_two_click_fsm_and_ssrf_guard() -> None:
    settings = Settings(demo_mode="replay", gcp_project_id="")
    broker = HandoffBroker(settings, GCPClientPool(settings))

    brief = RepAssistBrief(
        handoff_id="hof-test001",
        handoff_reason="restricted_action:refund_or_billing_credit",
        executive_summary="Customer billed twice for enterprise seat renewal ($4,850); requests immediate refund.",
        customer_sentiment="HIGH_CHURN_RISK",
        frustration_score=0.85,
        churn_risk="HIGH",
        suggested_draft_replies=[
            "I see the duplicate charge and have routed this directly to our Billing Escalations Lead [KB:SAAS-BILLING-ESC]."
        ],
        action_checklist=["Verify Stripe invoice pair", "Issue approved credit memo"],
        crm_category="billing_duplicate_charge",
        crm_priority="P1",
        payload_sha256=compute_payload_sha256({"handoff_id": "hof-test001"}),
    )

    rec = asyncio.run(
        broker.register_handoff(pack_id="saas_tech_support", ticket_id="saas_t02", brief=brief, live=False)
    )
    assert rec.state == HandoffActionState.HANDOFF_OPEN

    # Step 1a: Rep edits and prepares payload -> fresh SHA-256
    reviewed = asyncio.run(
        broker.review_and_prepare(
            handoff_id="hof-test001",
            rep_reply_text="Verified duplicate invoice pair; escalating to Billing Lead [KB:SAAS-BILLING-ESC].",
            crm_wrapup_note="Duplicate $4,850 invoice verified; awaiting Billing Lead credit approval.",
            crm_priority="P1",
            live=False,
        )
    )
    assert reviewed.state == HandoffActionState.REP_REVIEWED
    real_sha = reviewed.payload_sha256

    # Fail closed on tampered SHA-256
    with pytest.raises(ValueError, match="SHA-256"):
        asyncio.run(
            broker.approve_wrapup(
                handoff_id="hof-test001",
                payload_sha256="0" * 64,
                approved_by="rep-elena",
                live=False,
            )
        )

    # Step 1b: Click 1 of 2 approves with valid SHA-256 -> mints token
    approved = asyncio.run(
        broker.approve_wrapup(
            handoff_id="hof-test001",
            payload_sha256=real_sha,
            approved_by="rep-elena",
            live=False,
        )
    )
    assert approved.state == HandoffActionState.APPROVED_BY_REP
    assert approved.approval_token.startswith("rep-apr-")

    # Fail closed on invalid approval token
    with pytest.raises(ValueError, match="approval_token"):
        asyncio.run(
            broker.execute_crm_wrapup(
                handoff_id="hof-test001",
                payload_sha256=real_sha,
                approval_token="rep-apr-forged",
                live=False,
            )
        )

    # Fail closed on SSRF metadata webhook URL WITHOUT mutating FSM state
    with pytest.raises(ValueError):
        asyncio.run(
            broker.execute_crm_wrapup(
                handoff_id="hof-test001",
                payload_sha256=real_sha,
                approval_token=approved.approval_token,
                webhook_url="http://169.254.169.254/latest/meta-data/",
                live=False,
            )
        )
    assert broker.get_handoff("hof-test001").state == HandoffActionState.APPROVED_BY_REP

    # Now succeed cleanly on the same handoff without SSRF URL
    logged = asyncio.run(
        broker.execute_crm_wrapup(
            handoff_id="hof-test001",
            payload_sha256=real_sha,
            approval_token=approved.approval_token,
            live=False,
        )
    )
    assert logged.state == HandoffActionState.CRM_LOGGED
    assert logged.crm_ticket_ref.startswith("CRM-")
    assert len(broker.list_handoffs(pack_id="saas_tech_support")) == 1


def test_adaptive_coach_offline_grading_and_heatmap() -> None:
    registry = PackRegistry(PACKS_DIR)
    reg = registry.get_pack("regulated_sop_coach")
    settings = Settings(demo_mode="replay", gcp_project_id="")
    coach = AdaptiveCoachEngine(settings, GCPClientPool(settings))

    hm_before = coach.get_team_heatmap(reg)
    assert hm_before["total_learners"] == 4
    assert len(hm_before["topics"]) >= 3

    scenario = reg.coach_scenarios[0]
    strong_answer = (
        "Under [KB:" + "] and [KB:".join(scenario.required_clause_ids) + "], "
        + " ".join(scenario.rubric_points)
    )
    ev_pass, updated = asyncio.run(
        coach.evaluate_turn(
            pack=reg,
            scenario_id=scenario.scenario_id,
            learner_id="rep-jordan",
            learner_answer=strong_answer,
            live=False,
        )
    )
    assert ev_pass.score >= 0.80
    assert ev_pass.state == CoachSessionState.CERTIFIED
    assert updated.topic_scores[scenario.topic] >= 0.80

    ev_weak, _ = asyncio.run(
        coach.evaluate_turn(
            pack=reg,
            scenario_id=scenario.scenario_id,
            learner_id="rep-devon",
            learner_answer="Sure, I will just ship it right away without checking.",
            live=False,
        )
    )
    assert ev_weak.score < 0.80
    assert ev_weak.state == CoachSessionState.GRADED
    assert len(ev_weak.missed_clause_ids) >= 1


def test_replay_scrubber_and_roundtrip(tmp_path: Path) -> None:
    fake_home = "/" + "Users" + "/demoalice"
    fake_url = "https://svc-abc." + "run.app"
    fake_pnum = "projects/" + "123456789012"
    dirty = {
        "note": (
            f"Ran on demo-project-alpha {fake_pnum} by alice@corp-demo.example "
            f"at {fake_url} job bqjob_r12345_0001 from {fake_home}/repo"
        ),
        "nested": ["demo-project-alpha/dataset"],
    }
    clean = scrub_identifiers(dirty, project_id="demo-project-alpha")
    s = clean["note"]
    assert "demo-project-alpha" not in s
    assert "123456789012" not in s
    assert "alice@corp-demo.example" not in s
    assert fake_url not in s
    assert "bqjob_r12345_0001" not in s
    assert fake_home not in s
    assert "your-gcp-project" in clean["nested"][0]

    res = SupportResult(
        run_id="sup-roundtrip1",
        pack_id="saas_tech_support",
        ticket_id="saas_t01",
        customer_message="Pods failing with 403",
        scrubbed_message="Pods failing with 403",
        engine_id="adk_omnichannel_assist",
        synthesis_model="gemini-4-hydrogen",
        mode="live",
        routing_state=SupportRoutingState.DEFLECTED_SELF_SERVICE,
        confidence_score=0.94,
        customer_reply="Create a RoleBinding [KB:SAAS-K8S-RBAC-02].",
    )
    save_recording(
        tmp_path,
        result=res,
        stages=[{"stage_id": "intake", "label": "Intake", "status": "completed"}],
        project_id_to_scrub="demo-project-alpha",
    )
    # Requesting an unrecorded model falls back cleanly to gemini-4-hydrogen
    loaded = load_recording(
        tmp_path,
        engine_id="adk_omnichannel_assist",
        pack_id="saas_tech_support",
        synthesis_model="gemini-4-carbon",
        ticket_id="saas_t01",
    )
    assert loaded is not None
    loaded_res, loaded_stages = loaded
    assert loaded_res.mode == "replay"
    assert loaded_res.ticket_id == "saas_t01"
    assert len(loaded_stages) == 1
    assert len(list_all_recordings(tmp_path)) == 1


def test_stage_emitter_and_vision_helpers() -> None:
    q: asyncio.Queue = asyncio.Queue()
    em = RecordingStageEmitter(queue=q, arm="adk")

    async def _run() -> None:
        h = await em.start("s1", "Stage One", service="Vertex AI")
        await em.complete(h, detail="ok", chunk_count=3)

    asyncio.run(_run())
    ev_list = em.serialized_events()
    assert len(ev_list) == 2
    assert ev_list[-1]["status"] == "completed"
    assert ev_list[-1]["chunk_count"] == 3
    assert q.qsize() == 2

    assert extract_json_object('```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json_object('prefix {"ok": true} suffix') == {"ok": True}
    assert thinking_config_for("gemini-4-hydrogen", effort="LOW").thinking_level is not None
    assert thinking_config_for("gemini-2.5-flash").thinking_budget == 0


def test_optical_los_off_does_not_false_trigger_rma_dispatch() -> None:
    from app.core.citation_policy_critic import detect_restricted_action

    assert detect_restricted_action("PWR: Green, OPTICAL LOS: OFF, WAN: Blinking Amber") is None
    assert detect_restricted_action("ONT-XGS-2500 BLINKING RED OPTICAL LOS -40 dBm") == "hardware_rma_dispatch"
