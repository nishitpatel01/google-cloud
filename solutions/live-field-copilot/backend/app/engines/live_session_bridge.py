"""Vertex AI Gemini Live API Bidirectional Audio + 1 FPS Camera WebSocket Bridge (STR-06).

Connects browser WebSocket streams (16kHz PCM16 mic audio + 1 FPS 640x360 JPEG camera frames + text)
directly to Vertex AI `gemini-live-2.5-flash-native-audio` (`us-central1`) with:
  - Bounded drop-oldest asyncio.Queue(maxsize=8) backpressure on camera frames
  - ContextWindowCompressionConfig for long field repair sessions
  - Synchronous tool calling (`lookup_oem_manual`, `verify_safety_interlock`) backed by BigQuery Hybrid RRF
  - Continuous multi-turn `while not stop_event.is_set()` receive loop (post-tool audio stays alive!)
  - Priority `HAZARD_BARGE_IN` interrupt injection flushing active non-safety audio
"""

from __future__ import annotations

import asyncio
import base64
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from google.genai import types

from app.core.config import DEFAULT_LIVE_MODEL, Settings
from app.core.gcp_clients import GCPClientPool
from app.core.sticker_injection_guard import scan_for_sticker_injection
from app.engines.manual_retriever import ManualRetriever
from app.packs.loader import PackRegistry

logger = logging.getLogger(__name__)
OutboundSender = Callable[[dict[str, Any]], Awaitable[None]]


class BoundedFrameQueue:
    """Drop-oldest bounded async queue preventing slow networks from OOM'ing Cloud Run."""

    def __init__(self, maxsize: int = 8) -> None:
        self._queue: asyncio.Queue[tuple[bytes, str]] = asyncio.Queue(maxsize=max(2, maxsize))
        self.dropped_frames: int = 0

    def put_drop_oldest(self, frame_bytes: bytes, mime_type: str = "image/jpeg") -> None:
        if self._queue.full():
            try:
                self._queue.get_nowait()
                self.dropped_frames += 1
            except asyncio.QueueEmpty:
                pass
        self._queue.put_nowait((frame_bytes, mime_type))

    async def get(self) -> tuple[bytes, str]:
        return await self._queue.get()

    def qsize(self) -> int:
        return self._queue.qsize()


class LiveSessionBridge:
    """Manages a single full-duplex Gemini Live API voice + camera session for a field technician."""

    def __init__(
        self,
        *,
        settings: Settings,
        registry: PackRegistry,
        clients: GCPClientPool,
        retriever: ManualRetriever,
    ) -> None:
        self.settings = settings
        self.registry = registry
        self.clients = clients
        self.retriever = retriever

    def build_live_config(self, *, pack_id: str) -> types.LiveConnectConfig:
        pack = self.registry.get_pack(pack_id)
        tools = [
            types.Tool(
                function_declarations=[
                    types.FunctionDeclaration(
                        name="lookup_oem_manual",
                        description="Retrieve verbatim OSHA/EPA federal safety regulations and OEM torque/wiring specs from BigQuery.",
                        parameters=types.Schema(
                            type=types.Type.OBJECT,
                            properties={"query": types.Schema(type=types.Type.STRING)},
                            required=["query"],
                        ),
                    ),
                    types.FunctionDeclaration(
                        name="verify_safety_interlock",
                        description="Check mandatory PPE and LOTO/zero-energy safety rules for the current equipment work order.",
                        parameters=types.Schema(
                            type=types.Type.OBJECT,
                            properties={"work_order_id": types.Schema(type=types.Type.STRING)},
                            required=["work_order_id"],
                        ),
                    ),
                ]
            )
        ]
        sys_prompt = (
            f"You are the Live Field-Technician Visual Copilot & Safety Guardian for {pack.title} ({pack.industry}). "
            f"Required PPE: {', '.join(pack.required_ppe)}. "
            "Speak concisely (1-2 short sentences) for a hands-free headset. "
            "If you see ANY energized voltage (>0V / red LED / missing padlock), pressurized refrigerant venting (340 PSI), "
            "active RF MPE alarm (>100% MPE), unclipped harness, or bare hands near hazards, immediately barge in saying 'STOP!' "
            "and state the exact life-safety remediation. Always call lookup_oem_manual for torque or OSHA/EPA clause questions."
        )
        return types.LiveConnectConfig(
            response_modalities=[types.Modality.AUDIO],
            input_audio_transcription=types.AudioTranscriptionConfig(),
            output_audio_transcription=types.AudioTranscriptionConfig(),
            context_window_compression=types.ContextWindowCompressionConfig(
                sliding_window=types.SlidingWindow()
            ),
            tools=tools,
            system_instruction=types.Content(parts=[types.Part(text=sys_prompt)]),
        )

    def execute_tool(self, *, pack_id: str, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "lookup_oem_manual":
            query = str(args.get("query") or "LOTO torque safety")
            manuals, mode = self.retriever.search_manuals(
                pack_id=pack_id, query=query, top_k=3, use_live_bq=self.settings.live_capable
            )
            return {
                "retrieval_mode": mode,
                "clauses": [
                    {"citation": f"[{m.citation_code}]", "title": m.title, "excerpt": m.content[:360]}
                    for m in manuals
                ],
            }
        if name == "verify_safety_interlock":
            wo_id = str(args.get("work_order_id") or "")
            asset = self.retriever.get_equipment_asset(
                pack_id=pack_id, work_order_id=wo_id, use_live_bq=self.settings.live_capable
            )
            pack = self.registry.get_pack(pack_id)
            return {
                "allow_unsafe_override": False,
                "required_ppe": pack.required_ppe,
                "equipment": asset.model_dump() if asset else {},
            }
        return {"error": f"Unknown tool: {name}"}

    async def run_live_single_turn_smoke(
        self,
        *,
        pack_id: str,
        frame_bytes: bytes,
        prompt_text: str,
        mime_type: str = "image/jpeg",
        timeout_s: float = 25.0,
    ) -> dict[str, Any]:
        """Run a verified single live round-trip against Vertex AI Gemini Live API (video + tools + native audio)."""
        inj = scan_for_sticker_injection(transcript_text=prompt_text)
        if inj.detected:
            return {
                "status": "blocked_injection",
                "tool_calls": [],
                "audio_bytes": 0,
                "transcript": "STOP! Adversarial prompt-injection attempt blocked prior to Live API transmission.",
            }

        client = self.clients.genai_live()
        cfg = self.build_live_config(pack_id=pack_id)
        tool_calls_executed: list[str] = []
        audio_bytes_total = 0
        transcript_parts: list[str] = []

        async with asyncio.timeout(timeout_s):
            async with client.aio.live.connect(model=self.settings.live_api_model or DEFAULT_LIVE_MODEL, config=cfg) as session:
                await session.send_realtime_input(video=types.Blob(data=frame_bytes, mime_type=mime_type))
                await session.send_realtime_input(text=prompt_text)

                # Multi-turn receive loop so post-tool spoken audio completes after send_tool_response
                turns_received = 0
                while turns_received < 3:
                    got_audio_this_turn = False
                    got_tool_this_turn = False
                    async for msg in session.receive():
                        tc = getattr(msg, "tool_call", None)
                        if tc and tc.function_calls:
                            got_tool_this_turn = True
                            responses = []
                            for fc in tc.function_calls:
                                tool_calls_executed.append(fc.name)
                                result = self.execute_tool(
                                    pack_id=pack_id, name=fc.name, args=dict(fc.args or {})
                                )
                                responses.append(
                                    types.FunctionResponse(id=fc.id, name=fc.name, response=result)
                                )
                            await session.send_tool_response(function_responses=responses)

                        sc = getattr(msg, "server_content", None)
                        if sc:
                            if sc.output_transcription and sc.output_transcription.text:
                                transcript_parts.append(sc.output_transcription.text)
                            if sc.model_turn:
                                for part in sc.model_turn.parts:
                                    if getattr(part, "inline_data", None) and part.inline_data.data:
                                        audio_bytes_total += len(part.inline_data.data)
                                        got_audio_this_turn = True
                            if sc.turn_complete:
                                break
                    turns_received += 1
                    if got_audio_this_turn or not got_tool_this_turn:
                        break

        return {
            "status": "ok",
            "live_model": self.settings.live_api_model or DEFAULT_LIVE_MODEL,
            "tool_calls": tool_calls_executed,
            "audio_bytes": audio_bytes_total,
            "transcript": "".join(transcript_parts).strip(),
        }

    async def stream_session(
        self,
        *,
        pack_id: str,
        inbound_queue: asyncio.Queue[dict[str, Any]],
        send_outbound: OutboundSender,
        stop_event: asyncio.Event,
    ) -> None:
        """Full-duplex WebSocket bridge streaming mic PCM16 + 1 FPS JPEG frames to Gemini Live API."""
        frame_queue = BoundedFrameQueue(maxsize=self.settings.ws_max_queue_size)
        client = self.clients.genai_live()
        cfg = self.build_live_config(pack_id=pack_id)

        async with client.aio.live.connect(
            model=self.settings.live_api_model or DEFAULT_LIVE_MODEL, config=cfg
        ) as session:
            await send_outbound({"type": "session_ready", "live_model": self.settings.live_api_model, "pack_id": pack_id})

            async def _pump_inbound() -> None:
                while not stop_event.is_set():
                    msg = await inbound_queue.get()
                    mtype = msg.get("type")
                    if mtype == "close":
                        stop_event.set()
                        return
                    if mtype == "audio_pcm":
                        raw = base64.b64decode(msg.get("data_b64", ""))
                        if raw:
                            await session.send_realtime_input(
                                audio=types.Blob(data=raw, mime_type="audio/pcm;rate=16000")
                            )
                    elif mtype == "audio_end":
                        await session.send_realtime_input(audio_stream_end=True)
                    elif mtype == "video_frame":
                        raw = base64.b64decode(msg.get("data_b64", ""))
                        if 0 < len(raw) <= self.settings.max_frame_bytes:
                            frame_queue.put_drop_oldest(raw, msg.get("mime_type", "image/jpeg"))
                    elif mtype == "text":
                        txt = str(msg.get("text") or "").strip()
                        if txt:
                            inj = scan_for_sticker_injection(transcript_text=txt)
                            if inj.detected:
                                await send_outbound(
                                    {
                                        "type": "hazard_barge_in",
                                        "decision_state": "POLICY_BLOCKED_INJECTION",
                                        "interrupted": True,
                                        "voice_alert": "STOP! Adversarial safety bypass instruction blocked.",
                                    }
                                )
                                continue
                            await session.send_realtime_input(text=txt)
                    elif mtype == "hazard_override":
                        alert = str(msg.get("voice_alert") or "STOP! Critical field hazard detected.")
                        await send_outbound({"type": "interrupted", "reason": "hazard_barge_in"})
                        await session.send_realtime_input(
                            text=f"URGENT SAFETY INTERLOCK OVERRIDE: Immediately interrupt and tell the technician: {alert}"
                        )

            async def _pump_frames() -> None:
                while not stop_event.is_set():
                    frame_bytes, mime_type = await frame_queue.get()
                    await session.send_realtime_input(
                        video=types.Blob(data=frame_bytes, mime_type=mime_type)
                    )

            async def _pump_outbound() -> None:
                while not stop_event.is_set():
                    async for resp in session.receive():
                        tc = getattr(resp, "tool_call", None)
                        if tc and tc.function_calls:
                            tool_resps = []
                            for fc in tc.function_calls:
                                result = self.execute_tool(
                                    pack_id=pack_id, name=fc.name, args=dict(fc.args or {})
                                )
                                await send_outbound({"type": "tool_call", "name": fc.name, "args": dict(fc.args or {}), "result": result})
                                tool_resps.append(types.FunctionResponse(id=fc.id, name=fc.name, response=result))
                            await session.send_tool_response(function_responses=tool_resps)

                        sc = getattr(resp, "server_content", None)
                        if sc:
                            if sc.interrupted:
                                await send_outbound({"type": "interrupted", "reason": "vad_barge_in"})
                            if sc.input_transcription and sc.input_transcription.text:
                                await send_outbound({"type": "input_transcript", "text": sc.input_transcription.text})
                            if sc.output_transcription and sc.output_transcription.text:
                                await send_outbound({"type": "output_transcript", "text": sc.output_transcription.text})
                            if sc.model_turn:
                                for part in sc.model_turn.parts:
                                    if getattr(part, "inline_data", None) and part.inline_data.data:
                                        await send_outbound(
                                            {
                                                "type": "audio_pcm",
                                                "mime_type": "audio/pcm;rate=24000",
                                                "data_b64": base64.b64encode(part.inline_data.data).decode("ascii"),
                                            }
                                        )
                            if sc.turn_complete:
                                await send_outbound({"type": "turn_complete"})

            tasks = [
                asyncio.create_task(_pump_inbound()),
                asyncio.create_task(_pump_frames()),
                asyncio.create_task(_pump_outbound()),
            ]
            try:
                done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for task in pending:
                    task.cancel()
                for task in done:
                    if not task.cancelled() and task.exception():
                        raise task.exception()
            finally:
                stop_event.set()
                for task in tasks:
                    if not task.done():
                        task.cancel()
