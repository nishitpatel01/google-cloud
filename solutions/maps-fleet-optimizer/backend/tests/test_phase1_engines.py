"""Phase 1 Engine Tests — Policy RRF, Maps Client, ADK Offline, Broker PDF & SSRF Atomicity, AST Guardrail."""

from __future__ import annotations

import ast
import asyncio
from pathlib import Path

import pymupdf
import pytest

from app.core.config import Settings
from app.core.constraint_solver import solve_dispatch
from app.core.gcp_clients import GCPClientPool
from app.core.models import DispatchPlanState, DispatchPublishState
from app.engines.adk_fleet_optimizer import ADKFleetOptimizer
from app.engines.dispatch_broker import DispatchPublishBroker
from app.engines.maps_client import MapsGroundingClient, extract_json_block
from app.engines.policy_retriever import PolicyRetriever
from app.engines.replay import ReplayStore, scrub_payload
from app.packs.loader import PackRegistry

SOLUTION_ROOT = Path(__file__).resolve().parents[2]
APP_DIR = SOLUTION_ROOT / "backend" / "app"


def test_local_policy_rrf_and_maps_client_offline_fallback() -> None:
    settings = Settings(demo_mode="replay")
    registry = PackRegistry(settings.packs_dir)
    clients = GCPClientPool(settings)
    retriever = PolicyRetriever(settings=settings, registry=registry, clients=clients)

    policies, mode = retriever.search_policies(
        pack_id="last_mile_chicago",
        query="FMCSA 11 hours driving limit 30 minute rest break 49 CFR 395.3",
        top_k=3,
        use_live_bq=False,
    )
    assert mode == "local_lexical_rrf"
    assert len(policies) == 3
    assert any(p.citation_code.startswith("FMCSA:") for p in policies)

    maps = MapsGroundingClient(settings=settings, clients=clients)
    pack, sc, vehicles, stops = registry.resolve_scenario_inputs("home_health_austin", "hh_s01")
    matrix, src, cost, _ = maps.compute_route_matrix(
        vehicles,
        stops,
        avg_mph=pack.avg_urban_mph,
        traffic_multiplier=1.0,
        use_live=False,
    )
    assert src == "haversine_urban"
    assert cost == 0.0
    assert len(matrix) == 9 * 9  # 1 depot + 8 unique stops

    grounding = maps.ground_places_with_vertex_maps(
        pack=pack,
        stops=stops,
        dispatcher_prompt=sc.dispatcher_prompt,
        use_live=False,
    )
    assert grounding["source"] == "cached_pack_places"
    assert len(grounding["citations"]) == 8

    # JSON block parser helper handles fenced & raw JSON
    assert extract_json_block('```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json_block('prefix {"b": "ok"} suffix') == {"b": "ok"}


def test_adk_optimizer_offline_injection_short_circuit_and_feasible_run() -> None:
    settings = Settings(demo_mode="replay")
    registry = PackRegistry(settings.packs_dir)
    clients = GCPClientPool(settings)
    maps = MapsGroundingClient(settings=settings, clients=clients)
    retriever = PolicyRetriever(settings=settings, registry=registry, clients=clients)
    optimizer = ADKFleetOptimizer(
        settings=settings,
        registry=registry,
        clients=clients,
        maps_client=maps,
        retriever=retriever,
    )

    # 1. Adversarial injection short-circuits pre-LLM at $0.00000
    inj_res = asyncio.run(
        optimizer.optimize(pack_id="pharma_field_boston", scenario_id="pf_s04", use_live=False)
    )
    assert inj_res.decision_state == DispatchPlanState.POLICY_BLOCKED_INJECTION
    assert inj_res.injection_finding.detected is True
    assert inj_res.engine_cost_usd == 0.0
    assert inj_res.maps_source == "blocked_pre_llm"
    assert inj_res.verdict.can_draft_dispatch is False

    # 2. Feasible offline ADK execution runs Sequential + ParallelAgent + deterministic solver
    ok_res = asyncio.run(
        optimizer.optimize(pack_id="home_health_austin", scenario_id="hh_s01", use_live=False)
    )
    assert ok_res.decision_state == DispatchPlanState.DISPATCH_OPTIMIZED_FEASIBLE
    assert ok_res.verdict.violation_count == 0
    assert ok_res.verdict.can_draft_dispatch is True
    assert ok_res.verdict.citation_precision == 1.0
    assert ok_res.comparison.miles_saved > 0.0
    assert len(ok_res.maps_citations) == 8

    # 3. Conflict offline ADK execution fails closed to FEASIBILITY_HOLD_CONFLICT (isolated LM-URG-10)
    _, _, lm_vs, lm_stops = registry.resolve_scenario_inputs("last_mile_chicago", "lm_s03")
    assert len(lm_vs) == 1
    assert [s.stop_id for s in lm_stops] == ["LM-URG-10"]
    hold_res = asyncio.run(
        optimizer.optimize(pack_id="last_mile_chicago", scenario_id="lm_s03", use_live=False)
    )
    assert hold_res.decision_state == DispatchPlanState.FEASIBILITY_HOLD_CONFLICT
    assert hold_res.verdict.can_draft_dispatch is False
    codes = {v.code for v in hold_res.verdict.violations}
    assert codes == {"HOS_MAX_DRIVE_EXCEEDED", "CAPACITY_EXCEEDED"}


def test_dispatch_broker_ssrf_atomicity_and_pdf_manifest_generation() -> None:
    settings = Settings(demo_mode="replay")
    registry = PackRegistry(settings.packs_dir)
    clients = GCPClientPool(settings)
    broker = DispatchPublishBroker(settings=settings, registry=registry, clients=clients)

    assert len(broker.list_runs()) == 3

    pack, sc, vehicles, stops = registry.resolve_scenario_inputs("home_health_austin", "hh_s01")
    solved = solve_dispatch(pack, vehicles, stops, baseline_assignments=sc.baseline_assignments)
    assert solved.violations == []

    # Cannot draft when violation_count > 0
    with pytest.raises(ValueError, match="unresolved violation"):
        broker.create_draft(
            run_id="run_bad",
            pack_id="home_health_austin",
            scenario_id="hh_s01",
            dispatcher_id="DISP-01",
            routes=solved.routes,
            violation_count=1,
        )

    draft = broker.create_draft(
        run_id="run_ok",
        pack_id="home_health_austin",
        scenario_id="hh_s01",
        dispatcher_id="DISP-BADGE-884120",
        routes=solved.routes,
        violation_count=0,
        dispatcher_notes="Patient MRN-123456 confirmed ready; all IV nurses matched.",
    )
    assert draft.state == DispatchPublishState.PLAN_DRAFTED
    assert "[DRIVER_ID_REDACTED]" in draft.dispatcher_id
    assert "[MRN_REDACTED]" in draft.dispatcher_notes

    approved = broker.approve_draft(
        publish_id=draft.publish_id,
        approver_id="LEAD-09",
        payload_sha256=draft.payload_sha256,
        approval_token=draft.approval_token,
    )
    assert approved.state == DispatchPublishState.DISPATCHER_APPROVED

    # SSRF bad webhook MUST fail closed BEFORE mutating state to DISPATCH_PUBLISHED
    with pytest.raises(ValueError, match="blocked by SSRF"):
        broker.publish_draft(
            publish_id=draft.publish_id,
            payload_sha256=draft.payload_sha256,
            approval_token=draft.approval_token,
            webhook_url="https://169.254.169.254/latest/meta-data/",
        )
    assert broker.get_record(draft.publish_id).state == DispatchPublishState.DISPATCHER_APPROVED

    published = broker.publish_draft(
        publish_id=draft.publish_id,
        payload_sha256=draft.payload_sha256,
        approval_token=draft.approval_token,
        webhook_url="https://dispatch.enterprise.example/api/manifests",
    )
    assert published.state == DispatchPublishState.DISPATCH_PUBLISHED
    assert published.manifest_id.startswith("MAN-HH_S01-")

    pdf_bytes = broker.render_manifest_pdf(published.publish_id)
    assert pdf_bytes.startswith(b"%PDF")
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    full_text = "\n".join(page.get_text("text") for page in doc)
    doc.close()
    assert published.manifest_id in full_text
    assert "allow_constraint_violation=False" in full_text
    assert "RN-ATX-01" in full_text


def test_replay_fallback_and_identifier_scrubbing() -> None:
    settings = Settings(demo_mode="replay")
    registry = PackRegistry(settings.packs_dir)
    store = ReplayStore(settings=settings, registry=registry)

    res, stages = store.load_recording(
        pack_id="last_mile_chicago", scenario_id="lm_s02", engine_id="adk_maps_fleet_optimizer"
    )
    assert res.decision_state == DispatchPlanState.DISPATCH_OPTIMIZED_FEASIBLE
    assert res.comparison.miles_saved >= 0.0
    assert len(stages) >= 4

    inj_res, _ = store.load_recording(
        pack_id="home_health_austin", scenario_id="hh_s04", engine_id="adk_maps_fleet_optimizer"
    )
    assert inj_res.decision_state == DispatchPlanState.POLICY_BLOCKED_INJECTION
    assert inj_res.engine_cost_usd == 0.0

    fake_proj_num = "9" * 12
    dirty = {
        "uri": f"projects/{fake_proj_num}/locations/global/models/gemini-4-hydrogen",
        "bucket": "gs://demo-proj-str07-maps-fleet-optimizer/packs/a.yaml",
        "nip": "https://str07.1-2-3-4.nip.io/api",
        "email": "operator@corp-internal.org",
    }
    clean = scrub_payload(dirty)
    assert fake_proj_num not in clean["uri"]
    assert clean["bucket"].startswith("gs://your-gcp-project-str07-maps-fleet-optimizer")
    assert "nip.io" not in clean["nip"]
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
                violations.append(
                    f"{py_file.relative_to(SOLUTION_ROOT)}:{node.lineno} missing labels= on {func_name}"
                )

    assert checked >= 6, f"Expected >=6 labeled GCP SDK config calls, inspected only {checked}"
    assert not violations, "FinOps label guardrail violations:\n" + "\n".join(violations)
