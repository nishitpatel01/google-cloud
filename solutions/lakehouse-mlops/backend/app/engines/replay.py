"""Zero-credential Replay recorder, identifier scrubber, and deterministic SSE fixture player."""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any

from app.core.models import AnalysisResult

_BQ_JOB_ID_RE = re.compile(r"\bbqjob_[A-Za-z0-9_]+\b")
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_RUN_APP_RE = re.compile(r"https?://[A-Za-z0-9.-]+\.run\.app\b")
_PROJECT_NUM_RE = re.compile(r"(projects/)\d{6,15}\b")
_LOCAL_HOME_RE = re.compile(r"(?:/usr/local/[^/]+/home|/home|/Users)/[A-Za-z0-9._-]+")


def scrub_identifiers(obj: Any, *, project_id: str | None = None) -> Any:
    """Recursively strip GCP project IDs, job IDs, emails, and .run.app URLs from recordings."""
    if isinstance(obj, str):
        s = obj
        if project_id and project_id.strip():
            s = s.replace(project_id.strip(), "your-gcp-project")
        s = _BQ_JOB_ID_RE.sub("bqjob_redacted", s)
        s = _EMAIL_RE.sub("user@example.com", s)
        s = _RUN_APP_RE.sub("https://example.invalid", s)
        s = _PROJECT_NUM_RE.sub(r"\g<1>000000000000", s)
        s = _LOCAL_HOME_RE.sub("/home/user", s)
        return s
    if isinstance(obj, list):
        return [scrub_identifiers(v, project_id=project_id) for v in obj]
    if isinstance(obj, dict):
        return {str(k): scrub_identifiers(v, project_id=project_id) for k, v in obj.items()}
    return obj


def recording_path(
    recordings_dir: Path,
    *,
    engine_id: str,
    pack_id: str,
    synthesis_model: str,
    question_id: str,
) -> Path:
    return recordings_dir / engine_id / pack_id / synthesis_model / f"{question_id}.json"


def save_recording(
    recordings_dir: Path,
    *,
    result: AnalysisResult,
    stages: list[dict[str, Any]],
    project_id_to_scrub: str | None = None,
) -> Path:
    """Write an identifier-scrubbed Replay fixture JSON file."""
    target = recording_path(
        recordings_dir,
        engine_id=result.engine_id,
        pack_id=result.pack_id,
        synthesis_model=result.synthesis_model,
        question_id=result.question_id,
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = scrub_identifiers(
        {
            "result": result.model_copy(update={"mode": "replay"}).model_dump(),
            "stages": stages,
        },
        project_id=project_id_to_scrub,
    )
    target.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return target


def load_recording(
    recordings_dir: Path,
    *,
    engine_id: str,
    pack_id: str,
    synthesis_model: str,
    question_id: str,
) -> tuple[AnalysisResult, list[dict[str, Any]]] | None:
    """Load exact recording, falling back to default gemini-4-hydrogen if a different model wasn't recorded."""
    candidates = [
        recording_path(
            recordings_dir,
            engine_id=engine_id,
            pack_id=pack_id,
            synthesis_model=synthesis_model,
            question_id=question_id,
        ),
        recording_path(
            recordings_dir,
            engine_id=engine_id,
            pack_id=pack_id,
            synthesis_model="gemini-4-hydrogen",
            question_id=question_id,
        ),
    ]
    for path in candidates:
        if path.exists():
            raw = json.loads(path.read_text(encoding="utf-8"))
            return AnalysisResult(**raw["result"]), list(raw.get("stages", []))
    return None


def list_all_recordings(recordings_dir: Path) -> list[AnalysisResult]:
    """Load all recorded AnalysisResults across engines, packs, and models."""
    results: list[AnalysisResult] = []
    if not recordings_dir.exists():
        return results
    for path in sorted(recordings_dir.rglob("*.json")):
        if "mlops" in path.parts:
            continue
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if "result" in raw:
                results.append(AnalysisResult(**raw["result"]))
        except Exception:
            continue
    return results


async def replay_stages_to_queue(
    stages: list[dict[str, Any]],
    queue: asyncio.Queue[dict[str, Any]],
    *,
    speed: str = "4x",
) -> None:
    """Stream recorded LoopAgent stages smoothly to SSE queue at 1x, 4x, or instant cadence."""
    delay = 0.0 if speed == "instant" else (0.18 if speed == "1x" else 0.05)
    for st in stages:
        await queue.put({"type": "stage", "data": st})
        if delay > 0:
            await asyncio.sleep(delay)
