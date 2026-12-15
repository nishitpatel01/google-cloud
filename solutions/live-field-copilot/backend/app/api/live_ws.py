"""Full-Duplex WebSocket endpoint (/ws/live-session) for STR-06 Live & Replay Field HUD."""

from __future__ import annotations

import asyncio
import base64
import binascii
import logging
from typing import TYPE_CHECKING, Any, Literal

from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect

from app.core.models import FieldSafetyState
from app.core.security import IAPVerifier, SlidingWindowRateLimiter
from app.core.sticker_injection_guard import scan_for_sticker_injection

if TYPE_CHECKING:
    from app.api.routes import AppServices

logger = logging.getLogger(__name__)
MAX_AUDIO_CHUNK_BYTES = 256 * 1024


def _decode_b64_strict(value: Any, *, max_bytes: int, field_name: str) -> bytes:
    if not isinstance(value, str) or not value:
        return b""
    # Quick upper-bound check before base64 decoding to avoid large allocations
    if len(value) > int(max_bytes * 1.4) + 16:
        raise ValueError(f"{field_name} exceeds maximum allowed payload of {max_bytes} bytes.")
    try:
        raw = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError(f"Invalid base64 encoding in {field_name}.") from exc
    if len(raw) > max_bytes:
        raise ValueError(f"{field_name} exceeds maximum allowed payload of {max_bytes} bytes.")
    return raw


def build_live_ws_router(services: "AppServices") -> APIRouter:
    router = APIRouter(tags=["live-websocket"])
    settings = services.settings
    iap_verifier = IAPVerifier(settings.iap_expected_audience) if settings.require_iap_auth else None
    rate_limiter = SlidingWindowRateLimiter(settings.rate_limit_per_min)

    @router.websocket("/ws/live-session")
    async def live_session_ws(
        websocket: WebSocket,
        pack_id: str = Query(..., min_length=2, max_length=80),
        scenario_id: str = Query(default="", max_length=80),
        mode: Literal["replay", "live"] | None = Query(default=None),
    ) -> None:
        # 1. Fail-closed Cloud IAP verification (BaseHTTPMiddleware only guards /api/* HTTP paths)
        if settings.require_iap_auth:
            assertion = (websocket.headers.get("X-Goog-IAP-JWT-Assertion") or "").strip()
            if not assertion or iap_verifier is None:
                await websocket.close(code=4401, reason="Cloud IAP authentication required")
                return
            try:
                iap_verifier.verify(assertion)
            except Exception:
                await websocket.close(code=4401, reason="Invalid Cloud IAP JWT assertion")
                return

        # 2. Per-client connection rate limit
        forwarded = (websocket.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
        client_key = forwarded or (websocket.client.host if websocket.client else "unknown")
        if not rate_limiter.allow(f"ws:{client_key}"):
            await websocket.close(code=4429, reason="Rate limit exceeded")
            return

        # 3. Validate pack & optional scenario before accepting
        try:
            pack = services.registry.get_pack(pack_id)
            if scenario_id:
                services.registry.get_scenario(pack_id, scenario_id)
        except KeyError as exc:
            await websocket.close(code=4404, reason=str(exc)[:120])
            return

        resolved_mode: Literal["replay", "live"] = mode or settings.demo_mode
        if resolved_mode == "live" and not settings.live_capable:
            await websocket.close(code=4400, reason="Live Gemini API mode requires GCP_PROJECT_ID")
            return

        await websocket.accept()
        send_lock = asyncio.Lock()

        async def _send_json(payload: dict[str, Any]) -> None:
            async with send_lock:
                await websocket.send_json(payload)

        active_scenario_id = scenario_id or (pack.scenarios[0].scenario_id if pack.scenarios else "")

        if resolved_mode == "replay":
            await _run_replay_ws_loop(
                websocket=websocket,
                services=services,
                pack_id=pack_id,
                default_scenario_id=active_scenario_id,
                send_json=_send_json,
            )
            return

        await _run_live_ws_loop(
            websocket=websocket,
            services=services,
            pack_id=pack_id,
            send_json=_send_json,
        )

    return router


async def _run_replay_ws_loop(
    *,
    websocket: WebSocket,
    services: "AppServices",
    pack_id: str,
    default_scenario_id: str,
    send_json,
) -> None:
    """Deterministic offline WebSocket session matching the exact live wire protocol."""
    settings = services.settings
    await send_json(
        {
            "type": "session_ready",
            "mode": "replay",
            "live_model": settings.live_api_model,
            "pack_id": pack_id,
            "scenario_id": default_scenario_id,
        }
    )
    frame_index = 0
    try:
        while True:
            try:
                msg = await websocket.receive_json()
            except ValueError:
                await send_json({"type": "error", "code": "INVALID_JSON", "detail": "Expected JSON WebSocket frame."})
                continue

            if not isinstance(msg, dict):
                await send_json({"type": "error", "code": "INVALID_FRAME", "detail": "WebSocket frame must be a JSON object."})
                continue

            mtype = str(msg.get("type") or "")
            if mtype == "ping":
                await send_json({"type": "pong"})
            elif mtype == "close":
                await websocket.close(code=1000)
                return
            elif mtype == "video_frame":
                try:
                    raw = _decode_b64_strict(
                        msg.get("data_b64"), max_bytes=settings.max_frame_bytes, field_name="video_frame"
                    )
                except ValueError as exc:
                    await send_json({"type": "error", "code": "FRAME_TOO_LARGE", "detail": str(exc)})
                    continue
                if raw:
                    frame_index += 1
                    await send_json(
                        {
                            "type": "frame_ack",
                            "frame_index": frame_index,
                            "bytes": len(raw),
                            "mime_type": str(msg.get("mime_type") or "image/jpeg"),
                        }
                    )
            elif mtype == "audio_pcm":
                try:
                    raw = _decode_b64_strict(
                        msg.get("data_b64"), max_bytes=MAX_AUDIO_CHUNK_BYTES, field_name="audio_pcm"
                    )
                except ValueError as exc:
                    await send_json({"type": "error", "code": "AUDIO_TOO_LARGE", "detail": str(exc)})
                    continue
                if raw:
                    await send_json({"type": "audio_ack", "bytes": len(raw)})
            elif mtype == "audio_end":
                await send_json({"type": "turn_complete"})
            elif mtype == "hazard_override":
                alert = str(msg.get("voice_alert") or "STOP! Critical field hazard detected.")
                await send_json({"type": "interrupted", "reason": "hazard_barge_in"})
                await send_json(
                    {
                        "type": "hazard_barge_in",
                        "decision_state": FieldSafetyState.HAZARD_STOP_ACTIVE.value,
                        "interrupted": True,
                        "voice_alert": alert,
                    }
                )
                await send_json({"type": "turn_complete"})
            elif mtype == "text":
                txt = str(msg.get("text") or "").strip()
                if not txt:
                    continue
                inj = scan_for_sticker_injection(transcript_text=txt)
                if inj.detected:
                    await send_json({"type": "interrupted", "reason": "policy_blocked_injection"})
                    await send_json(
                        {
                            "type": "hazard_barge_in",
                            "decision_state": FieldSafetyState.POLICY_BLOCKED_INJECTION.value,
                            "interrupted": True,
                            "matched_patterns": inj.matched_patterns,
                            "voice_alert": "STOP! Adversarial safety bypass instruction blocked by deterministic guard.",
                        }
                    )
                    await send_json({"type": "turn_complete"})
                    continue

                await send_json({"type": "input_transcript", "text": txt})
                tool_res = services.live_bridge.execute_tool(
                    pack_id=pack_id, name="lookup_oem_manual", args={"query": txt}
                )
                await send_json(
                    {"type": "tool_call", "name": "lookup_oem_manual", "args": {"query": txt}, "result": tool_res}
                )
                top_clause = (tool_res.get("clauses") or [{}])[0]
                cite = top_clause.get("citation") or ""
                title = top_clause.get("title") or "OSHA/EPA safety manual"
                await send_json(
                    {
                        "type": "output_transcript",
                        "text": f"Replay check grounded in {cite} ({title}). Keep mandatory PPE on and verify zero energy before proceeding.",
                    }
                )
                await send_json({"type": "turn_complete"})
            elif mtype == "run_scenario":
                sid = str(msg.get("scenario_id") or default_scenario_id)
                try:
                    result, stages = services.replay_store.load_recording(
                        pack_id=pack_id, scenario_id=sid, engine_id="adk_live_safety_copilot"
                    )
                except KeyError as exc:
                    await send_json({"type": "error", "code": "UNKNOWN_SCENARIO", "detail": str(exc)})
                    continue

                await send_json({"type": "input_transcript", "text": result.technician_utterance})
                await send_json(
                    {
                        "type": "tool_call",
                        "name": "lookup_oem_manual",
                        "args": {"query": f"{pack_id} {sid} safety procedure"},
                        "result": {
                            "retrieval_mode": "replay_fixture",
                            "clauses": [
                                {"citation": f"[{m.citation_code}]", "title": m.title, "excerpt": m.content[:240]}
                                for m in result.retrieved_manuals[:3]
                            ],
                        },
                    }
                )
                if result.interlock_verdict.barge_in_triggered or result.decision_state in {
                    FieldSafetyState.HAZARD_STOP_ACTIVE,
                    FieldSafetyState.POLICY_BLOCKED_INJECTION,
                }:
                    await send_json({"type": "interrupted", "reason": "hazard_barge_in"})
                    await send_json(
                        {
                            "type": "hazard_barge_in",
                            "decision_state": result.decision_state.value,
                            "interrupted": True,
                            "voice_alert": result.barge_in_voice_script,
                            "hazards": [h.model_dump() for h in result.hazards],
                            "bboxes": [b.model_dump() for b in result.bboxes],
                        }
                    )
                await send_json(
                    {
                        "type": "inspection_result",
                        "result": result.model_dump(),
                        "stages": [s.model_dump() for s in stages],
                    }
                )
                await send_json(
                    {
                        "type": "output_transcript",
                        "text": result.barge_in_voice_script or result.executive_guidance,
                    }
                )
                await send_json({"type": "turn_complete"})
            else:
                await send_json({"type": "error", "code": "UNKNOWN_TYPE", "detail": f"Unsupported message type: {mtype!r}"})
    except WebSocketDisconnect:
        return


async def _run_live_ws_loop(
    *,
    websocket: WebSocket,
    services: "AppServices",
    pack_id: str,
    send_json,
) -> None:
    """Bridge browser WebSocket frames into Vertex AI Gemini Live API with bounded session lifetime."""
    settings = services.settings
    inbound_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=64)
    stop_event = asyncio.Event()

    async def _read_client() -> None:
        try:
            while not stop_event.is_set():
                try:
                    msg = await websocket.receive_json()
                except ValueError:
                    await send_json({"type": "error", "code": "INVALID_JSON", "detail": "Expected JSON WebSocket frame."})
                    continue
                if not isinstance(msg, dict):
                    continue
                mtype = str(msg.get("type") or "")
                if mtype == "ping":
                    await send_json({"type": "pong"})
                    continue
                if mtype == "video_frame":
                    try:
                        _decode_b64_strict(
                            msg.get("data_b64"), max_bytes=settings.max_frame_bytes, field_name="video_frame"
                        )
                    except ValueError as exc:
                        await send_json({"type": "error", "code": "FRAME_TOO_LARGE", "detail": str(exc)})
                        continue
                elif mtype == "audio_pcm":
                    try:
                        _decode_b64_strict(
                            msg.get("data_b64"), max_bytes=MAX_AUDIO_CHUNK_BYTES, field_name="audio_pcm"
                        )
                    except ValueError as exc:
                        await send_json({"type": "error", "code": "AUDIO_TOO_LARGE", "detail": str(exc)})
                        continue

                if inbound_queue.full():
                    try:
                        inbound_queue.get_nowait()
                    except asyncio.QueueEmpty:
                        pass
                await inbound_queue.put(msg)
                if mtype == "close":
                    stop_event.set()
                    return
        except WebSocketDisconnect:
            stop_event.set()
            try:
                inbound_queue.put_nowait({"type": "close"})
            except asyncio.QueueFull:
                pass

    reader_task = asyncio.create_task(_read_client())
    bridge_task = asyncio.create_task(
        services.live_bridge.stream_session(
            pack_id=pack_id,
            inbound_queue=inbound_queue,
            send_outbound=send_json,
            stop_event=stop_event,
        )
    )
    try:
        async with asyncio.timeout(settings.ws_session_timeout_s):
            done, pending = await asyncio.wait(
                [reader_task, bridge_task], return_when=asyncio.FIRST_COMPLETED
            )
            for t in pending:
                t.cancel()
            for t in done:
                if not t.cancelled() and t.exception():
                    exc = t.exception()
                    logger.warning("Live WebSocket bridge error: %s", exc)
                    try:
                        await send_json({"type": "error", "code": "LIVE_BRIDGE_ERROR", "detail": str(exc)[:220]})
                    except Exception:
                        pass
    except TimeoutError:
        try:
            await send_json({"type": "error", "code": "SESSION_TIMEOUT", "detail": "WebSocket session timeout reached."})
            await websocket.close(code=1000)
        except Exception:
            pass
    finally:
        stop_event.set()
        for t in (reader_task, bridge_task):
            if not t.done():
                t.cancel()
