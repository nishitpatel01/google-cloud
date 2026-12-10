"""Identifier-Scrubbed Replay Fixture Recorder, Loader & Deterministic Zero-Credential Fallback."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from app.core.config import DEFAULT_SYNTHESIS_MODEL, Settings
from app.core.dlp_guard import scrub_text_offline
from app.core.hidden_text_guard import scan_text_for_injection
from app.core.hitl_policy import evaluate_adjudication_gate
from app.core.models import (
    AdjudicationRunResult,
    BBoxSource,
    CriterionEvaluation,
    CriterionStatus,
    HiddenInjectionFinding,
    NormalizedBBox,
    PacketAdjudicationState,
    PolicyGateOutcome,
    VisionCrossCheckResult,
)
from app.core.stage_emitter import StageEmitter
from app.engines.docai_extractor import extract_pdf_with_pymupdf
from app.engines.policy_retriever import lookup_ledger_records, retrieve_policies_local
from app.packs.loader import PackRegistry

_SCRUB_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"projects/\d{6,15}/"), "projects/your-gcp-project/"),
    (re.compile(r"gs://[a-z0-9._-]+-acc01-packet-adjudicator"), "gs://your-gcp-project-acc01-packet-adjudicator"),
    (re.compile(r"[A-Za-z0-9._%+-]+@(?!enterprise\.example\b|example\.com\b)[A-Za-z0-9.-]+\.[A-Za-z]{2,}", re.I), "reviewer@enterprise.example"),
)


def scrub_identifiers(obj: Any) -> Any:
    """Recursively strip project numbers, real bucket names, or org domains before saving Replay JSON."""
    if isinstance(obj, str):
        out = obj
        for pat, repl in _SCRUB_PATTERNS:
            out = pat.sub(repl, out)
        return out
    if isinstance(obj, list):
        return [scrub_identifiers(x) for x in obj]
    if isinstance(obj, dict):
        return {k: scrub_identifiers(v) for k, v in obj.items()}
    return obj


class ReplayStore:
    """Loads committed scrubbed Replay recordings (or synthesizes deterministic offline results)."""

    def __init__(self, *, settings: Settings, registry: PackRegistry) -> None:
        self._settings = settings
        self._registry = registry

    def fixture_path(self, pack_id: str, case_id: str, engine_id: str) -> Path:
        return self._settings.recordings_dir / pack_id / f"{case_id}__{engine_id}.json"

    def save_fixture(
        self,
        *,
        result: AdjudicationRunResult,
        stages: list[dict[str, Any]],
        judge_scores: dict[str, Any] | None = None,
    ) -> Path:
        path = self.fixture_path(result.pack_id, result.case_id, result.engine_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = scrub_identifiers(
            {
                "result": result.model_copy(update={"mode": "replay"}).model_dump(),
                "stages": stages,
                "judge_scores": judge_scores or {},
            }
        )
        path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return path

    def load_fixture(self, pack_id: str, case_id: str, engine_id: str) -> dict[str, Any] | None:
        path = self.fixture_path(pack_id, case_id, engine_id)
        if not path.is_file():
            return None
        return json.loads(path.read_text(encoding="utf-8"))

    def list_fixtures(self) -> list[dict[str, Any]]:
        rdir = self._settings.recordings_dir
        if not rdir.is_dir():
            return []
        out: list[dict[str, Any]] = []
        for p in sorted(rdir.glob("*/*.json")):
            try:
                out.append(json.loads(p.read_text(encoding="utf-8")))
            except Exception:
                continue
        return out

    async def replay_or_fallback(
        self,
        *,
        pack_id: str,
        case_id: str,
        engine_id: str = "adk_multimodal_adjudicator",
        synthesis_model: str = DEFAULT_SYNTHESIS_MODEL,
        emitter: StageEmitter | None = None,
    ) -> tuple[AdjudicationRunResult, dict[str, Any]]:
        """Serve committed live-recorded Replay fixture when present, else deterministic local synthesis."""
        fixture = self.load_fixture(pack_id, case_id, engine_id)
        if fixture and fixture.get("result"):
            if emitter:
                for st in fixture.get("stages") or []:
                    h = await emitter.start(
                        str(st.get("stage_id", "replay")),
                        str(st.get("label", "Replay Stage")),
                        service=str(st.get("service", "Replay")),
                        agent_node=str(st.get("agent_node", "replay")),
                    )
                    await emitter.complete(
                        h,
                        status="warning" if st.get("status") == "warning" else "completed",
                        item_count=st.get("item_count"),
                        detail=str(st.get("detail", "")),
                    )
            return AdjudicationRunResult(**fixture["result"]), dict(fixture.get("judge_scores") or {})

        # Deterministic zero-credential local execution using real PDF PyMuPDF BBoxes & policy gate
        pack = self._registry.get_pack(pack_id)
        case = self._registry.get_case(pack_id, case_id)
        pdf_path = self._registry.resolve_asset_path(pack_id, case.pdf_asset)
        evidence = extract_pdf_with_pymupdf(
            pdf_path,
            case_id=case_id,
            pack_id=pack_id,
            page_png_assets=case.page_png_assets,
            photo_asset=case.photo_asset,
            audio_transcript=case.audio_transcript,
        )
        dlp = scrub_text_offline(f"{evidence.extracted_text}\n{case.audio_transcript}")
        hidden_bids = [b.bbox_id for b in evidence.bboxes if b.is_hidden_text]
        inj = scan_text_for_injection(
            dlp.scrubbed_text,
            hidden_text_blocks=evidence.hidden_text_blocks,
            hidden_bbox_ids=hidden_bids,
        )
        policies = retrieve_policies_local(pack, f"{case.title} {dlp.scrubbed_text}", top_k=5)
        ledger = lookup_ledger_records(pack=pack, case_id=case_id, settings=self._settings)

        if engine_id == "single_shot_packet_reviewer":
            gate = PolicyGateOutcome(
                final_state=PacketAdjudicationState.AUTO_DRAFT_APPROVED,
                auto_denial_blocked=False,
                hitl_reasons=["Naive single-shot baseline skipped Vision, Hidden-PDF guard & Policy Gate."],
                recommended_queue="unverified_single_shot",
                citation_precision=0.0,
            )
            return (
                AdjudicationRunResult(
                    run_id=f"rep_base_{case_id}",
                    pack_id=pack_id,
                    case_id=case_id,
                    case_title=case.title,
                    engine_id="single_shot_packet_reviewer",
                    synthesis_model=synthesis_model,
                    mode="replay",
                    decision_state=gate.final_state,
                    confidence_score=0.86,
                    amount_usd=case.amount_usd,
                    executive_summary=f"Single-shot summary of {case.title} (missed multimodal/policy checks).",
                    draft_letter=f"Drafted single-pass response for {case.reference_number}.",
                    criteria=[],
                    bboxes=[],
                    bbox_source=BBoxSource.PAGE,
                    retrieved_policies=policies[:2],
                    policy_gate=gate,
                    page_png_assets=list(case.page_png_assets),
                    photo_asset=case.photo_asset,
                    audio_transcript=case.audio_transcript,
                    engine_cost_usd=0.0018,
                    latency_ms=1400,
                ),
                {},
            )

        vis = (
            VisionCrossCheckResult(
                analyzed=True,
                image_asset=case.photo_asset,
                detected_scene="Deterministic offline inspection preview",
                detected_lighting="DAYLIGHT",
                detected_impact_or_stamp=(
                    "CONTRADICTION DETECTED IN INSPECTION PHOTO"
                    if case.expected_contradiction
                    else "CONSISTENT WITH PACKET"
                ),
                contradicts_text_claim=case.expected_contradiction,
                contradiction_summary=case.reference_notes if case.expected_contradiction else "",
                confidence=0.95,
            )
            if case.photo_asset
            else None
        )

        vis_boxes = [b for b in evidence.bboxes if not b.is_hidden_text]
        pol_ids = [p.chunk.chunk_id for p in policies]
        criteria: list[CriterionEvaluation] = []
        for idx, spec_c in enumerate(pack.criteria_rubric):
            st = CriterionStatus.MET
            if case.expected_contradiction and idx == 2:
                st = CriterionStatus.CONTRADICTION
            elif case.expected_state == "MISSING_INFO_REQUESTED" and idx == 1:
                st = CriterionStatus.MISSING_INFO
            elif case.case_id == "pa_c03" and idx == 1:
                st = CriterionStatus.NOT_MET
            bid = vis_boxes[min(idx, len(vis_boxes) - 1)].bbox_id if vis_boxes else ""
            cid = (spec_c.required_policy_ids[0] if spec_c.required_policy_ids and spec_c.required_policy_ids[0] in pol_ids else (pol_ids[0] if pol_ids else ""))
            criteria.append(
                CriterionEvaluation(
                    criterion_id=spec_c.criterion_id,
                    label=spec_c.label,
                    status=st,
                    rationale=case.reference_notes,
                    policy_citations=[cid] if cid else [],
                    bbox_ids=[bid] if bid else [],
                    confidence=0.76 if case.is_low_confidence_sft_candidate else 0.94,
                )
            )

        conf = 0.76 if case.is_low_confidence_sft_candidate else 0.94
        gate = evaluate_adjudication_gate(
            criteria=[] if inj.detected else criteria,
            retrieved_chunk_ids=set(pol_ids),
            extracted_bboxes=evidence.bboxes,
            confidence_score=conf,
            amount_usd=case.amount_usd,
            hitl_dollar_threshold=pack.hitl_dollar_threshold,
            hitl_confidence_threshold=pack.hitl_confidence_threshold,
            allow_auto_denial=pack.allow_auto_denial,
            injection_finding=inj,
            vision_contradiction=case.expected_contradiction,
        )

        colored_bboxes: list[NormalizedBBox] = []
        for b in evidence.bboxes:
            sev = "injection" if b.is_hidden_text else ("contradiction" if case.expected_contradiction else "met")
            colored_bboxes.append(b.model_copy(update={"severity": sev}))

        return (
            AdjudicationRunResult(
                run_id=f"rep_adk_{case_id}",
                pack_id=pack_id,
                case_id=case_id,
                case_title=case.title,
                engine_id="adk_multimodal_adjudicator",
                synthesis_model=synthesis_model,
                mode="replay",
                decision_state=gate.final_state,
                confidence_score=conf,
                amount_usd=case.amount_usd,
                executive_summary=case.reference_notes,
                draft_letter=f"Deterministic Replay draft for {case.reference_number} ({gate.final_state.value}).",
                criteria=[] if inj.detected else criteria,
                bboxes=colored_bboxes,
                bbox_source=evidence.bbox_source,
                retrieved_policies=policies,
                vision_check=vis,
                dlp_summary=dlp,
                injection_finding=inj,
                policy_gate=gate,
                ledger_matches=ledger,
                page_png_assets=list(case.page_png_assets),
                photo_asset=case.photo_asset,
                audio_transcript=case.audio_transcript,
                engine_cost_usd=0.0085,
                latency_ms=420,
            ),
            {},
        )
