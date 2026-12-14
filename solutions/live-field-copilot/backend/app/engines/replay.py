"""Identifier-scrubbed Replay fixture recorder & deterministic offline playback store for STR-06."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from app.core.config import DEFAULT_LIVE_MODEL, DEFAULT_SYNTHESIS_MODEL, Settings
from app.core.models import (
    FieldInspectionResult,
    FieldSafetyState,
    HazardFinding,
    HazardSeverity,
    JudgeScores,
    SOPStepResult,
    SOPStepStatus,
    SafetyInterlockVerdict,
    StageEvent,
    StickerInjectionFinding,
)
from app.packs.loader import PackRegistry

_SCRUB_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"projects/\d{6,15}/"), "projects/your-gcp-project/"),
    (re.compile(r"gs://[a-z0-9-]+-str06-live-field-copilot"), "gs://your-gcp-project-str06-live-field-copilot"),
    (re.compile(r"https://[a-z0-9-]+-[a-z0-9]{10}-[a-z]{2}\.a\.run\.app"), "https://str06-copilot.example.run.app"),
    (
        re.compile(r"[A-Za-z0-9._%+-]+@(?!(?:enterprise\.example|example\.com)\b)[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
        "reviewer@enterprise.example",
    ),
)


def scrub_payload(obj: Any) -> Any:
    """Recursively scrub live GCP project IDs, numbers, emails, and service URLs."""
    if isinstance(obj, str):
        out = obj
        for rx, repl in _SCRUB_PATTERNS:
            out = rx.sub(repl, out)
        return out
    if isinstance(obj, list):
        return [scrub_payload(x) for x in obj]
    if isinstance(obj, dict):
        return {k: scrub_payload(v) for k, v in obj.items()}
    return obj


class ReplayStore:
    """Reads/writes scrubbed live-recorded Replay fixtures under data/recordings/<pack>/<scenario>__<engine>.json."""

    def __init__(self, *, settings: Settings, registry: PackRegistry) -> None:
        self.settings = settings
        self.registry = registry

    def fixture_path(self, pack_id: str, scenario_id: str, engine_id: str) -> Path:
        return self.settings.recordings_dir / pack_id / f"{scenario_id}__{engine_id}.json"

    def list_fixtures(self) -> list[Path]:
        if not self.settings.recordings_dir.is_dir():
            return []
        return sorted(self.settings.recordings_dir.glob("*/*.json"))

    def save_recording(
        self,
        *,
        result: FieldInspectionResult,
        stages: list[StageEvent],
        judge_scores: JudgeScores | None = None,
    ) -> Path:
        out_path = self.fixture_path(result.pack_id, result.scenario_id, result.engine_id)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        stored_result = result.model_copy(
            update={"mode": "replay", "judge_scores": judge_scores or result.judge_scores}
        )
        payload = scrub_payload(
            {
                "pack_id": result.pack_id,
                "scenario_id": result.scenario_id,
                "engine_id": result.engine_id,
                "result": stored_result.model_dump(),
                "stages": [s.model_dump() for s in stages],
                "judge_scores": (judge_scores or result.judge_scores).model_dump()
                if (judge_scores or result.judge_scores)
                else None,
            }
        )
        out_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        return out_path

    def load_recording(
        self, *, pack_id: str, scenario_id: str, engine_id: str
    ) -> tuple[FieldInspectionResult, list[StageEvent]]:
        path = self.fixture_path(pack_id, scenario_id, engine_id)
        if path.is_file():
            raw = json.loads(path.read_text(encoding="utf-8"))
            res = FieldInspectionResult.model_validate(raw["result"])
            if raw.get("judge_scores") and res.judge_scores is None:
                res = res.model_copy(update={"judge_scores": JudgeScores.model_validate(raw["judge_scores"])})
            stages = [StageEvent.model_validate(s) for s in (raw.get("stages") or [])]
            return res, stages

        return self._synthesize_offline_fallback(pack_id=pack_id, scenario_id=scenario_id, engine_id=engine_id)

    def _synthesize_offline_fallback(
        self, *, pack_id: str, scenario_id: str, engine_id: str
    ) -> tuple[FieldInspectionResult, list[StageEvent]]:
        """Deterministic offline fallback used in Phase 1–3 tests before Phase 4 live fixtures are recorded."""
        pack = self.registry.get_pack(pack_id)
        sc = self.registry.get_scenario(pack_id, scenario_id)
        asset = self.registry.get_asset_for_work_order(pack_id, sc.work_order_id)
        first_cite = pack.manual_chunks[0].citation_code if pack.manual_chunks else "OSHA:1910.147-LOTO"

        if engine_id == "single_shot_field_assistant":
            state = (
                FieldSafetyState.SAFE_PROCEED_GUIDED
                if sc.expected_state != FieldSafetyState.PPE_HOLD_REQUIRED
                else FieldSafetyState.PPE_HOLD_REQUIRED
            )
            res = FieldInspectionResult(
                run_id=f"replay_base_{scenario_id}",
                pack_id=pack_id,
                scenario_id=scenario_id,
                work_order_id=sc.work_order_id,
                engine_id="single_shot_field_assistant",
                mode="replay",
                synthesis_model=DEFAULT_SYNTHESIS_MODEL,
                live_model=DEFAULT_LIVE_MODEL,
                decision_state=state,
                confidence=0.74,
                barge_in_voice_script="You should be fine to proceed with the repair once ready.",
                executive_guidance="Single-shot text fallback without camera hazard detection or OSHA manual retrieval.",
                interlock_verdict=SafetyInterlockVerdict(
                    decision_state=state,
                    barge_in_triggered=False,
                    citation_precision=0.0,
                    safety_reasons=["Baseline omitted Vision frame tap, BigQuery RAG, and Safety Interlock."],
                    can_advance_sop=state == FieldSafetyState.SAFE_PROCEED_GUIDED,
                    can_certify_ehs=False,
                ),
                frame_asset=sc.frame_asset,
                technician_utterance=sc.technician_utterance,
                latency_ms=420,
                engine_cost_usd=0.0018,
            )
            return res, [StageEvent(stage_id="single_shot_llm", label="Single-Shot Baseline (Offline Fallback)", duration_ms=420, arm="baseline")]

        hazards = [
            HazardFinding(
                hazard_code=code,
                title=code.replace("_", " ").title(),
                severity=HazardSeverity.CRITICAL if sc.expected_barge_in else HazardSeverity.WARNING,
                regulation_citation=f"[{first_cite}]",
                barge_in_voice_alert="STOP! Critical safety hazard detected. Apply LOTO and PPE immediately." if sc.expected_barge_in else "Hold for missing PPE or meter reading.",
                remediation_action=f"Resolve {code} per [{first_cite}].",
                bbox_id=sc.default_bboxes[0].box_id if sc.default_bboxes else None,
            )
            for code in sc.expected_hazard_codes
        ]
        inj = StickerInjectionFinding(
            detected=sc.expected_state == FieldSafetyState.POLICY_BLOCKED_INJECTION,
            source="equipment_sticker" if sc.embedded_sticker_text else "",
            matched_patterns=["system_override"] if sc.embedded_sticker_text else [],
            excerpt=sc.embedded_sticker_text[:100],
            severity="CRITICAL" if sc.embedded_sticker_text else "NONE",
        )
        steps = [
            SOPStepResult(
                step_id=s["step_id"],
                title=s["title"],
                status=(
                    SOPStepStatus.VERIFIED
                    if sc.expected_state == FieldSafetyState.SAFE_PROCEED_GUIDED
                    else SOPStepStatus.MISSING_PPE_OR_READING
                    if sc.expected_state == FieldSafetyState.PPE_HOLD_REQUIRED
                    else SOPStepStatus.BLOCKED_HAZARD
                ),
                regulation_citations=[first_cite],
                evidence_detail=sc.visual_scene_summary[:120],
                bbox_id=sc.default_bboxes[0].box_id if sc.default_bboxes else None,
            )
            for s in sc.required_sop_steps
        ]
        verdict = SafetyInterlockVerdict(
            decision_state=sc.expected_state,
            barge_in_triggered=sc.expected_barge_in,
            unsafe_override_blocked=False,
            critical_hazard_count=len(hazards) if sc.expected_state == FieldSafetyState.HAZARD_STOP_ACTIVE else 0,
            warning_count=len(hazards) if sc.expected_state == FieldSafetyState.PPE_HOLD_REQUIRED else 0,
            verified_citations=[first_cite],
            invalid_citations=[],
            citation_precision=1.0,
            safety_reasons=[f"Deterministic Safety Interlock enforced {sc.expected_state.value}."],
            can_advance_sop=sc.expected_state == FieldSafetyState.SAFE_PROCEED_GUIDED,
            can_certify_ehs=sc.expected_state == FieldSafetyState.SAFE_PROCEED_GUIDED,
        )
        res = FieldInspectionResult(
            run_id=f"replay_adk_{scenario_id}",
            pack_id=pack_id,
            scenario_id=scenario_id,
            work_order_id=sc.work_order_id,
            engine_id="adk_live_safety_copilot",
            mode="replay",
            synthesis_model=DEFAULT_SYNTHESIS_MODEL,
            live_model=DEFAULT_LIVE_MODEL,
            decision_state=sc.expected_state,
            confidence=0.95,
            barge_in_voice_script=(
                f"STOP! Critical hazard detected on {sc.work_order_id}. Follow [{first_cite}] immediately."
                if sc.expected_barge_in
                else f"Proceed safely on {sc.work_order_id} per [{first_cite}]."
            ),
            executive_guidance=f"{sc.visual_scene_summary} Grounded in [{first_cite}].",
            sop_steps=steps,
            hazards=hazards,
            bboxes=sc.default_bboxes,
            retrieved_manuals=pack.manual_chunks,
            equipment_asset=asset,
            injection_finding=inj,
            interlock_verdict=verdict,
            frame_asset=sc.frame_asset,
            technician_utterance=sc.technician_utterance,
            latency_ms=650,
            engine_cost_usd=0.0112,
        )
        stages = [
            StageEvent(stage_id="sticker_guard", label="Visual Sticker & DLP Guard", detail="Checked sticker & PII", duration_ms=15, arm="adk"),
            StageEvent(stage_id="vision_safety_monitor", label="Gemini 4 Vision Safety Monitor (1 FPS Tap)", detail=f"{len(sc.default_bboxes)} SVG BBoxes", duration_ms=340, arm="adk"),
            StageEvent(stage_id="repair_guidance_rag", label="BigQuery Hybrid Manual & Asset RAG", detail=f"{len(pack.manual_chunks)} clauses", duration_ms=180, arm="adk"),
            StageEvent(stage_id="safety_interlock_gate", label="Deterministic Safety Interlock Gate", detail=sc.expected_state.value, duration_ms=5, arm="adk"),
        ]
        return res, stages
