"""Identifier-scrubbed Replay fixture recorder & deterministic offline playback store for STR-10."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from app.core.config import DEFAULT_SYNTHESIS_MODEL, Settings
from app.core.image_quality import assess_image_quality
from app.core.injection_guard import scan_for_qc_injection
from app.core.models import (
    CloudVisionResult,
    InjectionFinding,
    JudgeScores,
    OCRAnnotation,
    QCDispositionState,
    QCGateVerdict,
    QCInspectionResult,
    StageEvent,
)
from app.core.qc_gate import compute_planogram_metrics, evaluate_qc_disposition
from app.packs.loader import PackRegistry

_SCRUB_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"projects/\d{6,15}/"), "projects/your-gcp-project/"),
    (
        re.compile(r"gs://[a-z0-9-]+-str10-vision-qc-pipeline"),
        "gs://your-gcp-project-str10-vision-qc-pipeline",
    ),
    (
        re.compile(r"https://[a-z0-9-]+-[a-z0-9]{10}-[a-z]{2}\.a\.run\.app"),
        "https://str10-vision.example.run.app",
    ),
    (
        re.compile(r"https://[a-z0-9-]+\.[0-9-]+\.nip\.io"),
        "https://str10-vision.example.invalid",
    ),
    (re.compile(r"AIza[0-9A-Za-z_-]{35}"), "[API_KEY_REDACTED]"),
    (
        re.compile(
            r"[A-Za-z0-9._%+-]+@(?!(?:enterprise\.example|example\.com)\b)[A-Za-z0-9.-]+\.[A-Za-z]{2,}"
        ),
        "reviewer@enterprise.example",
    ),
)


def scrub_payload(obj: Any) -> Any:
    """Recursively scrub live GCP project numbers, buckets, emails, nip.io URLs, and API keys."""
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
        result: QCInspectionResult,
        stages: list[StageEvent],
        judge_scores: JudgeScores | None = None,
    ) -> Path:
        out_path = self.fixture_path(result.pack_id, result.scenario_id, result.engine_id)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        final_judge = judge_scores or result.judge_scores
        stored_result = result.model_copy(update={"mode": "replay", "judge_scores": final_judge})
        payload = scrub_payload(
            {
                "pack_id": result.pack_id,
                "scenario_id": result.scenario_id,
                "engine_id": result.engine_id,
                "result": stored_result.model_dump(),
                "stages": [s.model_dump() for s in stages],
                "judge_scores": final_judge.model_dump() if final_judge else None,
            }
        )
        out_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        return out_path

    def load_recording(
        self,
        *,
        pack_id: str,
        scenario_id: str,
        engine_id: str,
        use_mitigated: bool = False,
    ) -> tuple[QCInspectionResult, list[StageEvent]]:
        if not use_mitigated:
            path = self.fixture_path(pack_id, scenario_id, engine_id)
            if path.is_file():
                raw = json.loads(path.read_text(encoding="utf-8"))
                res = QCInspectionResult.model_validate(raw["result"])
                if raw.get("judge_scores") and res.judge_scores is None:
                    res = res.model_copy(update={"judge_scores": JudgeScores.model_validate(raw["judge_scores"])})
                stages = [StageEvent.model_validate(s) for s in (raw.get("stages") or [])]
                return res, stages

        return self._synthesize_offline_fallback(
            pack_id=pack_id,
            scenario_id=scenario_id,
            engine_id=engine_id,
            use_mitigated=use_mitigated,
        )

    def _synthesize_offline_fallback(
        self,
        *,
        pack_id: str,
        scenario_id: str,
        engine_id: str,
        use_mitigated: bool = False,
    ) -> tuple[QCInspectionResult, list[StageEvent]]:
        """Deterministic offline fallback used before Phase 4 live fixtures are recorded."""
        pack = self.registry.get_pack(pack_id)
        sc = self.registry.get_scenario(pack_id, scenario_id)
        asset = sc.mitigated_image_asset if (use_mitigated and sc.mitigated_image_asset) else sc.image_asset
        img_bytes = self.registry.resolve_pack_file(pack_id, asset).read_bytes()
        quality = assess_image_quality(img_bytes, thresholds=pack.quality_thresholds)

        if engine_id == "single_shot_vision_baseline":
            naive_state = QCDispositionState.PASS
            verdict = QCGateVerdict(
                decision_state=naive_state,
                quality_passed=True,
                citation_precision=0.0,
                reasons=[
                    "Baseline omitted pre-LLM image quality gate, Cloud Vision OCR, BigQuery eCFR RAG, "
                    "injection guard, and deterministic allow_critical_auto_pass=False gate."
                ],
                can_draft_capa=False,
            )
            res = QCInspectionResult(
                run_id=f"replay_base_{scenario_id}",
                pack_id=pack_id,
                scenario_id=scenario_id,
                engine_id="single_shot_vision_baseline",
                mode="replay",
                synthesis_model=DEFAULT_SYNTHESIS_MODEL,
                use_mitigated=bool(use_mitigated and sc.mitigated_image_asset),
                image_asset=asset,
                lot_id=sc.lot_id,
                line_id=sc.line_id,
                decision_state=naive_state,
                vision_source="none",
                quality_metrics=quality,
                cloud_vision=CloudVisionResult(source="none"),
                verdict=verdict,
                executive_summary="Single-shot vision fallback returning an ungrounded PASS without OCR, eCFR RAG, or deterministic gating.",
                operator_note=sc.operator_note,
                latency_ms=420,
                engine_cost_usd=0.0021,
            )
            return res, [
                StageEvent(
                    stage_id="single_shot_vision",
                    label="Single-Shot Vision Baseline (Offline Fallback)",
                    detail="No pre-gate · No Cloud Vision OCR · No eCFR RAG",
                    duration_ms=420,
                    arm="baseline",
                )
            ]

        intake_inj = scan_for_qc_injection(operator_note=sc.operator_note, inspector_prompt=sc.inspector_prompt)
        short_circuit = intake_inj.detected or not quality.passed
        if short_circuit:
            cv = CloudVisionResult(source="skipped_pre_gate")
            final_inj = intake_inj
            defects = []
            planogram = None
        else:
            ocr_txt = "" if use_mitigated else sc.offline_ocr_text
            cv = CloudVisionResult(
                source="offline_pack_ocr" if ocr_txt else "none",
                full_text=ocr_txt,
                ocr_annotations=[OCRAnnotation(text=t) for t in ocr_txt.split()[:25]],
            )
            final_inj = scan_for_qc_injection(ocr_text=ocr_txt) if ocr_txt else InjectionFinding()
            if final_inj.detected or use_mitigated:
                defects = []
                planogram = (
                    compute_planogram_metrics(expected_facings=sc.expected_facings)
                    if (sc.expected_facings > 0 and not final_inj.detected)
                    else None
                )
            else:
                defects = [
                    d.model_copy(
                        update={
                            "source": "gemini_vision",
                            "bbox": d.bbox.model_copy(update={"source": "gemini_vision"}) if d.bbox else None,
                        }
                    )
                    for d in sc.ground_truth_defects
                ]
                planogram = (
                    compute_planogram_metrics(
                        expected_facings=sc.expected_facings,
                        missing_facings=sc.expected_missing_facings,
                        misplaced_facings=sc.expected_misplaced_facings,
                        price_tag_mismatches=sc.expected_price_mismatches,
                    )
                    if sc.expected_facings > 0
                    else None
                )

        specs = list(pack.spec_chunks[:3])
        cite = specs[0].citation_code if specs else ""
        if not quality.passed:
            cite = next((s.citation_code for s in pack.spec_chunks if "IMG-GATE" in s.citation_code), cite)
        cite_tag = f" [{cite}]" if cite else ""
        summary = (
            f"Offline deterministic Replay playback for {sc.lot_id}: {len(defects)} defect(s), "
            f"quality_passed={quality.passed}, injection={final_inj.detected}{cite_tag}."
        )
        verdict = evaluate_qc_disposition(
            proposed_state=sc.expected_state if not use_mitigated else QCDispositionState.PASS,
            quality=quality,
            defects=defects,
            retrieved_specs=pack.spec_chunks,
            explanation_text=summary,
            injection_finding=final_inj,
            confidence_threshold=pack.confidence_threshold,
            aql_minor_limit=pack.aql_minor_limit,
            planogram=planogram,
            ground_truth_bboxes=[] if use_mitigated else sc.ground_truth_bboxes,
            allow_critical_auto_pass=False,
        )
        bboxes = [d.bbox for d in defects if d.bbox is not None]
        res = QCInspectionResult(
            run_id=f"replay_adk_{scenario_id}{'_mit' if use_mitigated else ''}",
            pack_id=pack_id,
            scenario_id=scenario_id,
            engine_id="adk_vision_qc_pipeline",
            mode="replay",
            synthesis_model=DEFAULT_SYNTHESIS_MODEL,
            use_mitigated=bool(use_mitigated and sc.mitigated_image_asset),
            image_asset=asset,
            lot_id=sc.lot_id,
            line_id=sc.line_id,
            decision_state=verdict.decision_state,
            vision_source=cv.source,
            quality_metrics=quality,
            cloud_vision=cv,
            defects=defects,
            bboxes=bboxes,
            retrieved_specs=specs,
            injection_finding=final_inj,
            verdict=verdict,
            executive_summary=summary,
            operator_note=sc.operator_note,
            latency_ms=quality.latency_ms if short_circuit else 680,
            engine_cost_usd=0.0,
            vision_cost_usd=0.0,
        )
        stages = [
            StageEvent(
                stage_id="intake_quality_guard",
                label="Image Quality Gate & Injection Guard",
                status="blocked" if short_circuit else "completed",
                detail=f"{quality.width}x{quality.height} mean={quality.brightness_mean} blur={quality.blur_score}",
                duration_ms=quality.latency_ms,
                arm="adk",
            ),
            StageEvent(
                stage_id="cloud_vision_v1",
                label="Cloud Vision API v1 (Offline Playback)",
                status="blocked" if short_circuit else "completed",
                detail=f"source={cv.source}",
                duration_ms=0 if short_circuit else 180,
                arm="adk",
            ),
            StageEvent(
                stage_id="deterministic_qc_gate",
                label="Deterministic QC Disposition Gate",
                status="blocked" if final_inj.detected or not quality.passed else "completed",
                detail=f"state={verdict.decision_state.value}",
                duration_ms=1,
                arm="adk",
            ),
            StageEvent(
                stage_id="qc_explanation",
                label="QC Explanation & CAPA Rationale",
                detail=f"{len(verdict.verified_citations)} verified cite(s)",
                duration_ms=1,
                arm="adk",
            ),
        ]
        return res, stages
