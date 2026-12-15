"""Structured async SSE / WebSocket telemetry stage emitter & Replay recorder."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Literal

from app.core.models import StageEvent

StageCallback = Callable[[StageEvent], Awaitable[None]]


class StageEmitter:
    """Captures ordered stage telemetry and optionally forwards each event over SSE/WebSocket."""

    def __init__(self, callback: StageCallback | None = None, *, arm: str = "") -> None:
        self._callback = callback
        self._arm = arm
        self.events: list[StageEvent] = []

    async def emit(
        self,
        stage_id: str,
        label: str,
        detail: str = "",
        *,
        status: Literal["started", "completed", "blocked", "error"] = "completed",
        duration_ms: int = 0,
        arm: str | None = None,
    ) -> StageEvent:
        event = StageEvent(
            stage_id=stage_id,
            label=label,
            status=status,
            detail=detail,
            duration_ms=max(0, int(duration_ms)),
            arm=arm if arm is not None else self._arm,
        )
        self.events.append(event)
        if self._callback is not None:
            await self._callback(event)
        return event
