"""Structured stage-by-stage SSE telemetry emitter for ACC-01 Adjudication & Comparison streams."""

from __future__ import annotations

import asyncio
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Literal


@dataclass(frozen=True)
class AdjudicationStageEvent:
    stage_id: str
    label: str
    status: Literal["started", "completed", "warning", "failed"]
    service: str
    agent_node: str = "adjudication_coordinator"
    arm: str | None = None
    duration_ms: int = 0
    item_count: int | None = None
    detail: str = ""
    timestamp_iso: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class StageHandle:
    stage_id: str
    label: str
    service: str
    agent_node: str
    arm: str | None
    started_mono: float


class StageEmitter:
    """Async event emitter pushing AdjudicationStageEvents onto an optional SSE queue."""

    def __init__(
        self,
        queue: asyncio.Queue[dict[str, Any]] | None = None,
        *,
        arm: str | None = None,
    ) -> None:
        self._queue = queue
        self._arm = arm
        self.events: list[AdjudicationStageEvent] = []

    def _now_iso(self) -> str:
        return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")

    async def _push(self, event: AdjudicationStageEvent) -> None:
        self.events.append(event)
        if self._queue is not None:
            await self._queue.put({"type": "stage", "data": event.to_dict()})

    async def start(
        self,
        stage_id: str,
        label: str,
        *,
        service: str,
        agent_node: str = "adjudication_coordinator",
        detail: str = "",
        arm: str | None = None,
    ) -> StageHandle:
        eff_arm = arm if arm is not None else self._arm
        handle = StageHandle(
            stage_id=stage_id,
            label=label,
            service=service,
            agent_node=agent_node,
            arm=eff_arm,
            started_mono=time.perf_counter(),
        )
        await self._push(
            AdjudicationStageEvent(
                stage_id=stage_id,
                label=label,
                status="started",
                service=service,
                agent_node=agent_node,
                arm=eff_arm,
                duration_ms=0,
                detail=detail,
                timestamp_iso=self._now_iso(),
            )
        )
        return handle

    async def complete(
        self,
        handle: StageHandle,
        *,
        status: Literal["completed", "warning"] = "completed",
        item_count: int | None = None,
        detail: str = "",
    ) -> None:
        elapsed_ms = max(0, int((time.perf_counter() - handle.started_mono) * 1000))
        await self._push(
            AdjudicationStageEvent(
                stage_id=handle.stage_id,
                label=handle.label,
                status=status,
                service=handle.service,
                agent_node=handle.agent_node,
                arm=handle.arm,
                duration_ms=elapsed_ms,
                item_count=item_count,
                detail=detail[:400],
                timestamp_iso=self._now_iso(),
            )
        )

    async def fail(self, handle: StageHandle, *, error: BaseException | str) -> None:
        elapsed_ms = max(0, int((time.perf_counter() - handle.started_mono) * 1000))
        await self._push(
            AdjudicationStageEvent(
                stage_id=handle.stage_id,
                label=handle.label,
                status="failed",
                service=handle.service,
                agent_node=handle.agent_node,
                arm=handle.arm,
                duration_ms=elapsed_ms,
                detail=str(error)[:300],
                timestamp_iso=self._now_iso(),
            )
        )


class RecordingStageEmitter(StageEmitter):
    """Records all emitted stages cleanly for zero-credential Replay fixtures."""

    def serialized_events(self) -> list[dict[str, Any]]:
        return [ev.to_dict() for ev in self.events]
