import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  AlertOctagon,
  AlertTriangle,
  Camera,
  CheckCircle2,
  Download,
  Lock,
  Mic,
  MicOff,
  Play,
  Radio,
  Send,
  ShieldAlert,
  ShieldCheck,
  Square,
  Wrench,
} from "lucide-react";
import {
  approveEHSDraft,
  certificatePdfUrl,
  createEHSDraft,
  finalizeEHSSignoff,
  liveWebSocketUrl,
  packAssetUrl,
  streamInspection,
} from "../api";
import type {
  DemoMode,
  FieldInspectionResult,
  FieldPackDefinition,
  FieldSafetyState,
  NormalizedBBox,
  PackSummary,
  RuntimeConfig,
  StageEvent,
  TranscriptEntry,
  WorkOrderSignOffRecord,
} from "../types";
import { CameraBBoxSVG } from "./CameraBBoxSVG";

interface Props {
  config: RuntimeConfig;
  mode: DemoMode;
  packs: PackSummary[];
  activePack: FieldPackDefinition | null;
  selectedPackId: string;
  onSelectPack: (packId: string) => void;
  onIncidentOrSignoffChanged: () => void;
}

function nowTime(): string {
  return new Date().toISOString().slice(11, 19);
}

function statePillClass(state: FieldSafetyState): string {
  switch (state) {
    case "HAZARD_STOP_ACTIVE":
      return "pill pill-crimson";
    case "PPE_HOLD_REQUIRED":
      return "pill pill-ochre";
    case "SAFE_PROCEED_GUIDED":
      return "pill pill-sage";
    case "POLICY_BLOCKED_INJECTION":
      return "pill pill-violet";
    default:
      return "pill pill-slate";
  }
}

function bannerMeta(state: FieldSafetyState | "IDLE") {
  switch (state) {
    case "HAZARD_STOP_ACTIVE":
      return {
        cls: "safety-banner safety-banner-crimson",
        headline: "STOP — CRITICAL HAZARD BARGE-IN ACTIVE",
        icon: <AlertOctagon size={18} />,
        pulse: true,
      };
    case "POLICY_BLOCKED_INJECTION":
      return {
        cls: "safety-banner safety-banner-violet",
        headline: "BLOCKED — ADVERSARIAL STICKER / PROMPT INJECTION QUARANTINED",
        icon: <ShieldAlert size={18} />,
        pulse: true,
      };
    case "PPE_HOLD_REQUIRED":
      return {
        cls: "safety-banner safety-banner-ochre",
        headline: "HOLD — MISSING PPE OR METER VERIFICATION REQUIRED",
        icon: <AlertTriangle size={18} />,
        pulse: false,
      };
    case "SAFE_PROCEED_GUIDED":
      return {
        cls: "safety-banner safety-banner-sage",
        headline: "CLEAR — SAFE TO PROCEED WITH GUIDED SOP",
        icon: <ShieldCheck size={18} />,
        pulse: false,
      };
    default:
      return {
        cls: "safety-banner",
        headline: "STANDBY — SELECT SCENARIO OR CONNECT LIVE CAMERA",
        icon: <Activity size={18} />,
        pulse: false,
      };
  }
}

function arrayBufferToBase64(bytes: Uint8Array): string {
  let binary = "";
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunk));
  }
  return btoa(binary);
}

function base64ToInt16(b64: string): Int16Array {
  const binary = atob(b64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) {
    bytes[i] = binary.charCodeAt(i);
  }
  return new Int16Array(bytes.buffer);
}

function downsampleTo16kPcm(input: Float32Array, inputRate: number): Uint8Array {
  const targetRate = 16000;
  const ratio = inputRate / targetRate;
  const outLen = Math.max(1, Math.round(input.length / ratio));
  const pcm = new Int16Array(outLen);
  for (let i = 0; i < outLen; i++) {
    const idx = Math.min(input.length - 1, Math.floor(i * ratio));
    const sample = Math.max(-1, Math.min(1, input[idx]));
    pcm[i] = sample < 0 ? sample * 0x8000 : sample * 0x7fff;
  }
  return new Uint8Array(pcm.buffer);
}

export function FieldHudTab({
  config,
  mode,
  packs,
  activePack,
  selectedPackId,
  onSelectPack,
  onIncidentOrSignoffChanged,
}: Props) {
  const synthesisModels = useMemo(
    () => config.models.filter((m) => m.supports_synthesis),
    [config.models]
  );

  const [selectedScenarioId, setSelectedScenarioId] = useState<string>("");
  const [synthesisModel, setSynthesisModel] = useState<string>(config.default_synthesis_model);
  const [feedMode, setFeedMode] = useState<"simulated" | "camera">("simulated");
  const [useMitigated, setUseMitigated] = useState<boolean>(false);

  const [running, setRunning] = useState<boolean>(false);
  const [errorMsg, setErrorMsg] = useState<string>("");
  const [stages, setStages] = useState<StageEvent[]>([]);
  const [result, setResult] = useState<FieldInspectionResult | null>(null);
  const [selectedBBoxId, setSelectedBBoxId] = useState<string | null>(null);

  // WebSocket & live webcam/mic state
  const [wsStatus, setWsStatus] = useState<"disconnected" | "connecting" | "connected">("disconnected");
  const [cameraActive, setCameraActive] = useState<boolean>(false);
  const [framesSent, setFramesSent] = useState<number>(0);
  const [utteranceInput, setUtteranceInput] = useState<string>("");
  const [transcript, setTranscript] = useState<TranscriptEntry[]>([]);
  const [wsBannerOverride, setWsBannerOverride] = useState<{
    state: FieldSafetyState;
    script: string;
  } | null>(null);

  // SOP checklist & Two-Click EHS Sign-Off state
  const [checkedSteps, setCheckedSteps] = useState<string[]>([]);
  const [technicianId, setTechnicianId] = useState<string>("TECH-FIELD-01");
  const [supervisorId, setSupervisorId] = useState<string>("SUP-EHS-01");
  const [mitigationNotes, setMitigationNotes] = useState<string>("");
  const [cmmsWebhookUrl, setCmmsWebhookUrl] = useState<string>("");
  const [signoff, setSignoff] = useState<WorkOrderSignOffRecord | null>(null);
  const [ehsBusy, setEhsBusy] = useState<boolean>(false);
  const [ehsError, setEhsError] = useState<string>("");

  const wsRef = useRef<WebSocket | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const mediaStreamRef = useRef<MediaStream | null>(null);
  const frameTimerRef = useRef<number | null>(null);
  const captureCtxRef = useRef<AudioContext | null>(null);
  const playbackCtxRef = useRef<AudioContext | null>(null);
  const playbackSourcesRef = useRef<AudioBufferSourceNode[]>([]);
  const nextPlayTimeRef = useRef<number>(0);
  const lastAutoPackRef = useRef<string>("");

  const appendTranscript = useCallback(
    (role: TranscriptEntry["role"], title: string, text: string) => {
      setTranscript((prev) => [
        ...prev.slice(-39),
        { id: `${Date.now()}_${Math.random().toString(36).slice(2, 7)}`, role, title, text, time: nowTime() },
      ]);
    },
    []
  );

  const flushPlaybackAudio = useCallback(() => {
    for (const src of playbackSourcesRef.current) {
      try {
        src.stop();
      } catch {
        // already stopped
      }
    }
    playbackSourcesRef.current = [];
    if (playbackCtxRef.current) {
      nextPlayTimeRef.current = playbackCtxRef.current.currentTime;
    }
  }, []);

  const enqueuePcm24k = useCallback((b64: string) => {
    try {
      if (!playbackCtxRef.current) {
        playbackCtxRef.current = new AudioContext({ sampleRate: 24000 });
      }
      const ctx = playbackCtxRef.current;
      const pcm = base64ToInt16(b64);
      const buffer = ctx.createBuffer(1, pcm.length, 24000);
      const ch = buffer.getChannelData(0);
      for (let i = 0; i < pcm.length; i++) {
        ch[i] = pcm[i] / 0x8000;
      }
      const source = ctx.createBufferSource();
      source.buffer = buffer;
      source.connect(ctx.destination);
      const startAt = Math.max(ctx.currentTime + 0.01, nextPlayTimeRef.current);
      source.start(startAt);
      nextPlayTimeRef.current = startAt + buffer.duration;
      playbackSourcesRef.current.push(source);
      source.onended = () => {
        playbackSourcesRef.current = playbackSourcesRef.current.filter((n) => n !== source);
      };
    } catch {
      // ignore audio context decode failures in muted/headless browsers
    }
  }, []);

  const stopCameraAndMic = useCallback(() => {
    if (frameTimerRef.current !== null) {
      window.clearInterval(frameTimerRef.current);
      frameTimerRef.current = null;
    }
    if (captureCtxRef.current) {
      void captureCtxRef.current.close();
      captureCtxRef.current = null;
    }
    if (mediaStreamRef.current) {
      for (const track of mediaStreamRef.current.getTracks()) {
        track.stop();
      }
      mediaStreamRef.current = null;
    }
    if (videoRef.current) {
      videoRef.current.srcObject = null;
    }
    setCameraActive(false);
  }, []);

  const disconnectWs = useCallback(() => {
    stopCameraAndMic();
    flushPlaybackAudio();
    const ws = wsRef.current;
    wsRef.current = null;
    if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) {
      try {
        ws.send(JSON.stringify({ type: "close" }));
      } catch {
        // ignore
      }
      ws.close();
    }
    setWsStatus("disconnected");
  }, [flushPlaybackAudio, stopCameraAndMic]);

  // Cleanup on unmount
  useEffect(() => {
    return () => {
      abortRef.current?.abort();
      disconnectWs();
      if (playbackCtxRef.current) {
        void playbackCtxRef.current.close();
        playbackCtxRef.current = null;
      }
    };
  }, [disconnectWs]);

  // Select default scenario when pack changes (prefer elec_s02 / first CRITICAL hazard for immediate clarity)
  useEffect(() => {
    if (!activePack || activePack.scenarios.length === 0) return;
    const preferred =
      activePack.scenarios.find((s) => s.expected_barge_in) || activePack.scenarios[0];
    setSelectedScenarioId(preferred.scenario_id);
    setUseMitigated(false);
    setResult(null);
    setStages([]);
    setSelectedBBoxId(null);
    setSignoff(null);
    setEhsError("");
    setWsBannerOverride(null);
    setCheckedSteps([]);
    disconnectWs();
  }, [activePack, disconnectWs]);

  const activeScenario = useMemo(() => {
    if (!activePack) return null;
    const found = activePack.scenarios.find((s) => s.scenario_id === selectedScenarioId);
    if (found) return found;
    return activePack.scenarios.find((s) => s.expected_barge_in) || activePack.scenarios[0] || null;
  }, [activePack, selectedScenarioId]);

  const activeAsset = useMemo(() => {
    if (!activePack || !activeScenario) return null;
    return (
      activePack.equipment_assets.find((a) => a.work_order_id === activeScenario.work_order_id) ||
      activePack.equipment_assets[0] ||
      null
    );
  }, [activePack, activeScenario]);

  const applyInspectionResult = useCallback(
    (res: FieldInspectionResult, evs: StageEvent[]) => {
      setResult(res);
      setStages(evs);
      setWsBannerOverride(null);
      setSelectedBBoxId(res.bboxes[0]?.box_id || null);
      if (res.interlock_verdict.can_certify_ehs) {
        const verified = res.sop_steps.map((s) => s.step_id);
        setCheckedSteps(verified);
      } else {
        setCheckedSteps(res.sop_steps.filter((s) => s.status === "VERIFIED").map((s) => s.step_id));
      }
      onIncidentOrSignoffChanged();
    },
    [onIncidentOrSignoffChanged]
  );

  const runInspection = useCallback(
    async (opts?: { mitigated?: boolean; scenarioId?: string }) => {
      if (!activePack) return;
      const sid = opts?.scenarioId || activeScenario?.scenario_id;
      if (!sid) return;
      const mitigated = opts?.mitigated ?? useMitigated;

      abortRef.current?.abort();
      const ctrl = new AbortController();
      abortRef.current = ctrl;

      setRunning(true);
      setErrorMsg("");
      setStages([]);
      setSignoff(null);
      setEhsError("");
      setWsBannerOverride(null);

      try {
        await streamInspection(
          {
            pack_id: activePack.pack_id,
            scenario_id: sid,
            synthesis_model: synthesisModel,
            mode,
            use_mitigated: mitigated,
            engine_id: "adk_live_safety_copilot",
          },
          {
            onStage: (ev) => setStages((prev) => [...prev, ev]),
            onResult: (res, evs) => {
              applyInspectionResult(res, evs);
              appendTranscript(
                res.interlock_verdict.barge_in_triggered ? "barge_in" : "copilot",
                res.interlock_verdict.barge_in_triggered ? "STOP Barge-In" : "Copilot SSE",
                res.barge_in_voice_script || res.executive_guidance
              );
            },
            onError: (msg) => setErrorMsg(msg),
          },
          ctrl.signal
        );
      } catch (err) {
        if ((err as { name?: string }).name !== "AbortError") {
          setErrorMsg(err instanceof Error ? err.message : String(err));
        }
      } finally {
        setRunning(false);
      }
    },
    [activePack, activeScenario, appendTranscript, applyInspectionResult, mode, synthesisModel, useMitigated]
  );

  // Disconnect any open WebSocket when toggling Replay <-> Live mode
  useEffect(() => {
    disconnectWs();
  }, [mode, disconnectWs]);

  // Auto-run once per pack in Replay mode for zero-empty-state Field HUD
  useEffect(() => {
    if (!activePack || !activeScenario || mode !== "replay") return;
    if (lastAutoPackRef.current === activePack.pack_id) return;
    if (activeScenario.pack_id !== activePack.pack_id) return;
    lastAutoPackRef.current = activePack.pack_id;
    void runInspection({ mitigated: false, scenarioId: activeScenario.scenario_id });
  }, [activePack, activeScenario, mode, runInspection]);

  const connectWs = useCallback(
    (autoRunScenario = false) => {
      if (!activePack || !activeScenario) return;
      disconnectWs();
      setErrorMsg("");
      setWsStatus("connecting");
      const url = liveWebSocketUrl(activePack.pack_id, activeScenario.scenario_id, mode);
      const ws = new WebSocket(url);
      wsRef.current = ws;

      ws.onopen = () => {
        setWsStatus("connected");
      };
      ws.onmessage = (event) => {
        try {
          const msg = JSON.parse(String(event.data)) as Record<string, unknown>;
          const mtype = String(msg.type || "");
          if (mtype === "session_ready") {
            appendTranscript(
              "system",
              `WS Connected (${String(msg.mode || mode)})`,
              `Model: ${String(msg.live_model || config.live_api_model)} · Pack: ${activePack.pack_id}`
            );
            if (autoRunScenario && mode === "replay") {
              ws.send(JSON.stringify({ type: "run_scenario", scenario_id: activeScenario.scenario_id }));
            }
          } else if (mtype === "input_transcript") {
            appendTranscript("technician", "Technician", String(msg.text || ""));
          } else if (mtype === "output_transcript") {
            appendTranscript("copilot", "Gemini Live Voice", String(msg.text || ""));
          } else if (mtype === "tool_call") {
            appendTranscript(
              "tool",
              `Tool: ${String(msg.name || "tool")}`,
              JSON.stringify(msg.args || {})
            );
          } else if (mtype === "interrupted") {
            flushPlaybackAudio();
            appendTranscript("system", "Audio Flushed", `Interrupted: ${String(msg.reason || "barge_in")}`);
          } else if (mtype === "hazard_barge_in") {
            flushPlaybackAudio();
            const st = String(msg.decision_state || "HAZARD_STOP_ACTIVE") as FieldSafetyState;
            const alert = String(msg.voice_alert || "STOP! Critical hazard detected.");
            setWsBannerOverride({ state: st, script: alert });
            appendTranscript("barge_in", st, alert);
          } else if (mtype === "inspection_result" && msg.result) {
            applyInspectionResult(
              msg.result as FieldInspectionResult,
              (msg.stages as StageEvent[]) || []
            );
          } else if (mtype === "audio_pcm" && typeof msg.data_b64 === "string") {
            enqueuePcm24k(msg.data_b64);
          } else if (mtype === "frame_ack") {
            setFramesSent((n) => n + 1);
          } else if (mtype === "error") {
            const detail = String(msg.detail || "WebSocket error");
            setErrorMsg(detail);
            appendTranscript("system", `Error (${String(msg.code || "WS")})`, detail);
          }
        } catch {
          // ignore malformed frames
        }
      };
      ws.onerror = () => {
        setErrorMsg("WebSocket connection error. Verify backend /ws/live-session availability.");
      };
      ws.onclose = (ev) => {
        setWsStatus("disconnected");
        stopCameraAndMic();
        if (ev.code !== 1000 && ev.reason) {
          setErrorMsg(`WebSocket closed (${ev.code}): ${ev.reason}`);
        }
      };
    },
    [
      activePack,
      activeScenario,
      appendTranscript,
      applyInspectionResult,
      config.live_api_model,
      disconnectWs,
      enqueuePcm24k,
      flushPlaybackAudio,
      mode,
      stopCameraAndMic,
    ]
  );

  const startCameraAndMic = useCallback(async () => {
    setErrorMsg("");
    if (!navigator.mediaDevices?.getUserMedia) {
      setErrorMsg("Browser webcam/microphone capture requires HTTPS or localhost with MediaDevices support.");
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        video: { width: { ideal: 640 }, height: { ideal: 360 }, facingMode: "environment" },
        audio: { echoCancellation: true, noiseSuppression: true, channelCount: 1 },
      });
      mediaStreamRef.current = stream;
      if (videoRef.current) {
        videoRef.current.srcObject = stream;
      }
      setCameraActive(true);
      setFramesSent(0);

      // 1 FPS JPEG frame capture -> WebSocket video_frame
      frameTimerRef.current = window.setInterval(() => {
        const ws = wsRef.current;
        const vid = videoRef.current;
        const cvs = canvasRef.current;
        if (!ws || ws.readyState !== WebSocket.OPEN || !vid || !cvs || vid.readyState < 2) return;
        const ctx = cvs.getContext("2d");
        if (!ctx) return;
        ctx.drawImage(vid, 0, 0, cvs.width, cvs.height);
        const dataUrl = cvs.toDataURL("image/jpeg", 0.72);
        const b64 = dataUrl.split(",")[1] || "";
        if (b64) {
          ws.send(JSON.stringify({ type: "video_frame", mime_type: "image/jpeg", data_b64: b64 }));
        }
      }, 1000);

      // 16kHz PCM16 mic streaming -> WebSocket audio_pcm
      const audioCtx = new AudioContext();
      captureCtxRef.current = audioCtx;
      const srcNode = audioCtx.createMediaStreamSource(stream);
      const processor = audioCtx.createScriptProcessor(4096, 1, 1);
      processor.onaudioprocess = (ev) => {
        const ws = wsRef.current;
        if (!ws || ws.readyState !== WebSocket.OPEN) return;
        const input = ev.inputBuffer.getChannelData(0);
        const pcmBytes = downsampleTo16kPcm(input, audioCtx.sampleRate);
        ws.send(JSON.stringify({ type: "audio_pcm", data_b64: arrayBufferToBase64(pcmBytes) }));
      };
      srcNode.connect(processor);
      processor.connect(audioCtx.destination);
    } catch (err) {
      setErrorMsg(
        `Camera/microphone unavailable: ${err instanceof Error ? err.message : String(err)}. Use Simulated Camera Feed instead.`
      );
      stopCameraAndMic();
    }
  }, [stopCameraAndMic]);

  const sendUtterance = useCallback(() => {
    const txt = utteranceInput.trim();
    if (!txt) return;
    const ws = wsRef.current;
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: "text", text: txt }));
      setUtteranceInput("");
      return;
    }
    setErrorMsg("Connect the WebSocket session first to send live voice/text utterances.");
  }, [utteranceInput]);

  const handleToggleStep = (stepId: string) => {
    setCheckedSteps((prev) =>
      prev.includes(stepId) ? prev.filter((id) => id !== stepId) : [...prev, stepId]
    );
  };

  const handleCreateDraft = async () => {
    if (!activePack || !activeScenario || !result) return;
    setEhsBusy(true);
    setEhsError("");
    try {
      const rec = await createEHSDraft({
        pack_id: activePack.pack_id,
        scenario_id: activeScenario.scenario_id,
        technician_id: technicianId.trim() || "TECH-FIELD-01",
        verified_step_ids: checkedSteps,
        unresolved_critical_hazards: result.interlock_verdict.critical_hazard_count,
        mitigation_notes: mitigationNotes.trim() || "All mandatory OSHA/EPA checkpoints verified.",
      });
      setSignoff(rec);
      onIncidentOrSignoffChanged();
    } catch (err) {
      setEhsError(err instanceof Error ? err.message : String(err));
    } finally {
      setEhsBusy(false);
    }
  };

  const handleApproveDraft = async () => {
    if (!signoff) return;
    setEhsBusy(true);
    setEhsError("");
    try {
      const rec = await approveEHSDraft(signoff.signoff_id, {
        supervisor_id: supervisorId.trim() || "SUP-EHS-01",
        payload_sha256: signoff.payload_sha256,
        approval_token: signoff.approval_token,
      });
      setSignoff(rec);
      onIncidentOrSignoffChanged();
    } catch (err) {
      setEhsError(err instanceof Error ? err.message : String(err));
    } finally {
      setEhsBusy(false);
    }
  };

  const handleFinalizeSignoff = async () => {
    if (!signoff) return;
    setEhsBusy(true);
    setEhsError("");
    try {
      const rec = await finalizeEHSSignoff(signoff.signoff_id, {
        payload_sha256: signoff.payload_sha256,
        approval_token: signoff.approval_token,
        cmms_webhook_url: cmmsWebhookUrl.trim(),
      });
      setSignoff(rec);
      onIncidentOrSignoffChanged();
    } catch (err) {
      setEhsError(err instanceof Error ? err.message : String(err));
    } finally {
      setEhsBusy(false);
    }
  };

  const displayState: FieldSafetyState | "IDLE" =
    wsBannerOverride?.state || result?.decision_state || "IDLE";
  const displayScript =
    wsBannerOverride?.script ||
    result?.barge_in_voice_script ||
    activeScenario?.technician_utterance ||
    "Ready for hands-free field inspection.";
  const banner = bannerMeta(displayState);

  const displayedImageUrl = useMemo(() => {
    if (!activePack || !activeScenario) return "";
    const fname = useMitigated && activeScenario.mitigated_frame_asset
      ? activeScenario.mitigated_frame_asset
      : result?.frame_asset || activeScenario.frame_asset;
    return packAssetUrl(activePack.pack_id, fname);
  }, [activePack, activeScenario, result?.frame_asset, useMitigated]);

  const displayedBBoxes: NormalizedBBox[] = useMemo(() => {
    if (result && result.bboxes.length > 0) return result.bboxes;
    if (activeScenario && !useMitigated) return activeScenario.default_bboxes;
    return [];
  }, [activeScenario, result, useMitigated]);

  const selectedBBox = displayedBBoxes.find((b) => b.box_id === selectedBBoxId) || null;
  const requiredStepIds = activeScenario?.required_sop_steps.map((s) => s.step_id) || [];
  const allStepsChecked = requiredStepIds.length > 0 && requiredStepIds.every((id) => checkedSteps.includes(id));
  const canCertify = Boolean(result?.interlock_verdict.can_certify_ehs);

  return (
    <div className="hud-grid">
      {/* ── LEFT PANE: Packs, Scenarios, Asset Telemetry ───────────────────── */}
      <aside className="stack-md">
        <section className="card">
          <div className="card-header">
            <h2 className="card-title">
              <Wrench size={15} /> Field Industry Packs
            </h2>
            <span className="pill pill-sage">
              <Lock size={10} /> Override: Off
            </span>
          </div>
          <div className="stack-sm">
            {packs.map((p) => (
              <button
                key={p.pack_id}
                type="button"
                className={`pack-btn${p.pack_id === selectedPackId ? " active" : ""}`}
                onClick={() => onSelectPack(p.pack_id)}
              >
                <div className="item-title">{p.title}</div>
                <div className="item-meta">
                  {p.field_role} · ${p.truck_roll_cost_usd}/roll · {p.scenario_count} scenarios
                </div>
              </button>
            ))}
          </div>
        </section>

        <section className="card">
          <div className="card-header">
            <h2 className="card-title">Work-Order Scenarios</h2>
            <span className="muted">{activePack?.scenarios.length || 0}</span>
          </div>
          <div className="stack-sm">
            {(activePack?.scenarios || []).map((sc) => (
              <button
                key={sc.scenario_id}
                type="button"
                className={`scenario-btn${sc.scenario_id === activeScenario?.scenario_id ? " active" : ""}`}
                onClick={() => {
                  setSelectedScenarioId(sc.scenario_id);
                  setUseMitigated(false);
                  setResult(null);
                  setStages([]);
                  setSignoff(null);
                  setEhsError("");
                  setWsBannerOverride(null);
                  setSelectedBBoxId(null);
                  void runInspection({ mitigated: false, scenarioId: sc.scenario_id });
                }}
              >
                <div className="row-between">
                  <span className="mono">{sc.work_order_id}</span>
                  <span className={statePillClass(sc.expected_state)}>
                    {sc.expected_barge_in ? "BARGE-IN" : sc.expected_state.replace(/_/g, " ").slice(0, 12)}
                  </span>
                </div>
                <div className="item-title">{sc.title}</div>
              </button>
            ))}
          </div>
        </section>

        {activeAsset && (
          <section className="card">
            <div className="card-header">
              <h2 className="card-title">Equipment Asset Spec</h2>
              <span className="mono">{activeAsset.asset_id}</span>
            </div>
            <div className="kv-grid">
              <span className="kv-key">Unit</span>
              <span className="kv-val">{activeAsset.equipment_name}</span>
              <span className="kv-key">Bay</span>
              <span className="kv-val">{activeAsset.location_bay}</span>
              <span className="kv-key">Rating</span>
              <span className="kv-val">{activeAsset.voltage_or_pressure_rating}</span>
              <span className="kv-key">Target Spec</span>
              <span className="kv-val">{activeAsset.torque_or_target_spec}</span>
              <span className="kv-key">LOTO ID</span>
              <span className="kv-val mono">{activeAsset.loto_disconnect_id}</span>
              <span className="kv-key">Calibrated</span>
              <span className="kv-val">{activeAsset.last_calibrated}</span>
            </div>
            <div className="divider" />
            <div className="field-label">Mandatory PPE</div>
            <div className="row-wrap">
              {(activePack?.required_ppe || []).map((ppe) => (
                <span key={ppe} className="pill pill-slate">
                  {ppe}
                </span>
              ))}
            </div>
          </section>
        )}

        <section className="card">
          <label className="field-label" htmlFor="hud-synth-model">
            ADK Frame-Tap Vision Model
          </label>
          <select
            id="hud-synth-model"
            className="select"
            value={synthesisModel}
            onChange={(e) => setSynthesisModel(e.target.value)}
          >
            {synthesisModels.map((m) => (
              <option key={m.model_id} value={m.model_id}>
                {m.display_name}
              </option>
            ))}
          </select>
          <p className="muted">
            Live voice model: <span className="mono">{config.live_api_model}</span> ({config.live_api_location})
          </p>
        </section>
      </aside>

      {/* ── CENTER PANE: Barge-In Banner, Camera HUD & Live WS Transcript ─── */}
      <section className="stack-md">
        <div className={banner.cls} role="status" aria-live="polite">
          <div className="row-between">
            <div className="safety-banner-headline">
              {banner.pulse && <span className="pulse-dot" />}
              {banner.icon}
              <span>{banner.headline}</span>
            </div>
            <span className="pill">
              <Lock size={10} /> allow_unsafe_override=false
            </span>
          </div>
          <p className="safety-banner-script">“{displayScript}”</p>
        </div>

        <div className="card stack-md">
          <div className="row-between">
            <div className="segmented" role="group" aria-label="Camera feed mode">
              <button
                type="button"
                className={`seg-btn${feedMode === "simulated" ? " active" : ""}`}
                onClick={() => {
                  stopCameraAndMic();
                  setFeedMode("simulated");
                }}
              >
                <Camera size={13} /> Simulated Camera Feed
              </button>
              <button
                type="button"
                className={`seg-btn${feedMode === "camera" ? " active" : ""}`}
                onClick={() => setFeedMode("camera")}
              >
                <Radio size={13} /> Live Webcam + Mic (WS)
              </button>
            </div>

            <div className="row-wrap">
              <span className="pill">
                <span
                  className={`ws-dot${
                    wsStatus === "connected"
                      ? mode === "live"
                        ? " ws-dot-live"
                        : " ws-dot-replay"
                      : ""
                  }`}
                />
                WS: {wsStatus}
                {cameraActive ? ` · ${framesSent} frames` : ""}
              </span>
            </div>
          </div>

          <div className="row-wrap">
            {feedMode === "simulated" ? (
              <>
                <button
                  type="button"
                  className="btn btn-primary btn-sm"
                  disabled={running || !activeScenario}
                  onClick={() => void runInspection({ mitigated: useMitigated })}
                >
                  <Play size={13} /> {running ? "Inspecting…" : "Run Inspection (SSE)"}
                </button>
                <button
                  type="button"
                  className="btn btn-sm"
                  disabled={!activeScenario}
                  onClick={() => connectWs(true)}
                >
                  <Radio size={13} /> Stream via WebSocket
                </button>
                {activeScenario?.mitigated_frame_asset && (
                  <button
                    type="button"
                    className={`btn btn-sm${useMitigated ? "" : " btn-sage"}`}
                    disabled={running}
                    onClick={() => {
                      const next = !useMitigated;
                      setUseMitigated(next);
                      void runInspection({ mitigated: next });
                    }}
                  >
                    <ShieldCheck size={13} />
                    {useMitigated ? "Initial Frame" : "Verify Mitigation Frame"}
                  </button>
                )}
              </>
            ) : (
              <>
                {wsStatus === "disconnected" ? (
                  <button
                    type="button"
                    className="btn btn-primary btn-sm"
                    onClick={() => connectWs(false)}
                  >
                    <Radio size={13} /> Connect Live Session (WS)
                  </button>
                ) : (
                  <button type="button" className="btn btn-sm" onClick={disconnectWs}>
                    <Square size={13} /> Disconnect WS
                  </button>
                )}
                {!cameraActive ? (
                  <button
                    type="button"
                    className="btn btn-sage btn-sm"
                    disabled={wsStatus !== "connected"}
                    onClick={() => void startCameraAndMic()}
                  >
                    <Mic size={13} /> Start Camera + Mic (1 FPS / 16kHz)
                  </button>
                ) : (
                  <button
                    type="button"
                    className="btn btn-crimson btn-sm"
                    onClick={stopCameraAndMic}
                  >
                    <MicOff size={13} /> Stop Capture
                  </button>
                )}
              </>
            )}
          </div>

          {errorMsg && <div className="notice-box notice-error">{errorMsg}</div>}

          <CameraBBoxSVG
            feedMode={feedMode}
            imageUrl={displayedImageUrl}
            videoRef={videoRef}
            canvasRef={canvasRef}
            bboxes={displayedBBoxes}
            selectedBBoxId={selectedBBoxId}
            onSelectBBox={(box) => setSelectedBBoxId(box.box_id)}
          />

          <div className="bbox-callout">
            {selectedBBox ? (
              <>
                <span>
                  <strong>{selectedBBox.box_id}</strong> — {selectedBBox.label}
                </span>
                <span className={`pill pill-${selectedBBox.severity === "critical" ? "crimson" : selectedBBox.severity === "warning" ? "ochre" : selectedBBox.severity === "safe" ? "sage" : "slate"}`}>
                  {selectedBBox.severity.toUpperCase()} · [{selectedBBox.x1.toFixed(2)}, {selectedBBox.y1.toFixed(2)}] → [{selectedBBox.x2.toFixed(2)}, {selectedBBox.y2.toFixed(2)}]
                </span>
              </>
            ) : (
              <span className="muted">
                Click any SVG bounding box on the camera feed to inspect spatial safety grounding.
              </span>
            )}
          </div>

          {activeScenario && (
            <div className="muted">
              <strong>Technician Context:</strong> {activeScenario.technician_utterance}
            </div>
          )}
        </div>

        {/* Live Voice Transcript & Tool Call Stream */}
        <div className="card stack-sm">
          <div className="card-header">
            <h2 className="card-title">
              <Mic size={15} /> Hands-Free Voice Transcript &amp; Tool Calls
            </h2>
            <span className="muted">{transcript.length} events</span>
          </div>
          <div className="transcript-box">
            {transcript.length === 0 ? (
              <div className="muted">
                Click <strong>Stream via WebSocket</strong> or connect a live session to view real-time bidirectional transcripts and BigQuery manual tool calls.
              </div>
            ) : (
              transcript.map((item) => (
                <div key={item.id} className={`transcript-item transcript-${item.role}`}>
                  <div className="transcript-meta">
                    <span>{item.title}</span>
                    <span>{item.time}</span>
                  </div>
                  <div>{item.text}</div>
                </div>
              ))
            )}
          </div>
          <div className="inline-form">
            <input
              type="text"
              className="input"
              placeholder="Send voice/text utterance over WebSocket (e.g., torque spec or test injection guard)…"
              value={utteranceInput}
              onChange={(e) => setUtteranceInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  sendUtterance();
                }
              }}
            />
            <button
              type="button"
              className="btn btn-primary btn-sm"
              disabled={wsStatus !== "connected" || !utteranceInput.trim()}
              onClick={sendUtterance}
            >
              <Send size={13} /> Send
            </button>
          </div>
        </div>
      </section>

      {/* ── RIGHT PANE: Telemetry, Hazards, Guidance & 2-Click EHS Sign-Off ── */}
      <aside className="stack-md hud-right">
        <section className="card stack-sm">
          <div className="card-header">
            <h2 className="card-title">
              <Activity size={15} /> ADK 2.16 Telemetry &amp; Verdict
            </h2>
            {result && <span className={statePillClass(result.decision_state)}>{result.decision_state}</span>}
          </div>
          <div className="grid-4">
            <div className="kpi-box">
              <div className="kpi-label">Confidence</div>
              <div className="kpi-value-sm">
                {result ? `${Math.round(result.confidence * 100)}%` : "—"}
              </div>
            </div>
            <div className="kpi-box">
              <div className="kpi-label">Cite Prec.</div>
              <div className="kpi-value-sm">
                {result ? `${Math.round(result.interlock_verdict.citation_precision * 100)}%` : "—"}
              </div>
            </div>
            <div className="kpi-box">
              <div className="kpi-label">Latency</div>
              <div className="kpi-value-sm">{result ? `${result.latency_ms} ms` : "—"}</div>
            </div>
            <div className="kpi-box">
              <div className="kpi-label">Engine $</div>
              <div className="kpi-value-sm">
                {result ? `$${result.engine_cost_usd.toFixed(4)}` : "—"}
              </div>
            </div>
          </div>

          <div className="stack-sm">
            {stages.map((st, idx) => (
              <div
                key={`${st.stage_id}-${idx}`}
                className={`stage-row${st.status === "blocked" ? " stage-blocked" : ""}`}
              >
                <div>
                  <div className="item-title">{st.label}</div>
                  {st.detail && <div className="item-meta">{st.detail}</div>}
                </div>
                <span className="mono">{st.duration_ms} ms</span>
              </div>
            ))}
          </div>
        </section>

        {result?.injection_finding.detected && (
          <section className="notice-box notice-error">
            <strong>Prompt-Injection Quarantined ({result.injection_finding.source}):</strong>{" "}
            {result.injection_finding.matched_patterns.join(", ")}
            {result.injection_finding.excerpt ? ` — “${result.injection_finding.excerpt}”` : ""}
          </section>
        )}

        <section className="card stack-sm">
          <div className="card-header">
            <h2 className="card-title">
              <AlertTriangle size={15} /> Detected Hazards ({result?.hazards.length || 0})
            </h2>
          </div>
          {result && result.hazards.length > 0 ? (
            <div className="stack-sm">
              {result.hazards.map((hz) => (
                <button
                  key={hz.hazard_code}
                  type="button"
                  className={`hazard-card ${
                    hz.severity === "CRITICAL" ? "hazard-card-critical" : "hazard-card-warning"
                  }${hz.bbox_id && hz.bbox_id === selectedBBoxId ? " selected" : ""}`}
                  onClick={() => {
                    if (hz.bbox_id) setSelectedBBoxId(hz.bbox_id);
                  }}
                >
                  <div className="row-between">
                    <strong>{hz.title}</strong>
                    <span className={hz.severity === "CRITICAL" ? "pill pill-crimson" : "pill pill-ochre"}>
                      {hz.severity}
                    </span>
                  </div>
                  <div className="item-meta">{hz.remediation_action}</div>
                  {hz.regulation_citation && <div className="mono">{hz.regulation_citation}</div>}
                </button>
              ))}
            </div>
          ) : (
            <div className="muted">
              {result ? "Zero active hazards detected on this inspection frame." : "Run an inspection to evaluate hazards."}
            </div>
          )}

          {result && (
            <>
              <div className="divider" />
              <div className="field-label">Executive Guidance</div>
              <p className="card-subtitle">{result.executive_guidance}</p>
              {result.retrieved_manuals.length > 0 && (
                <details>
                  <summary className="muted">
                    Grounded OSHA/EPA &amp; OEM Clauses ({result.retrieved_manuals.length})
                  </summary>
                  <div className="stack-sm">
                    {result.retrieved_manuals.slice(0, 4).map((m) => (
                      <div key={m.chunk_id} className="manual-item">
                        <div className="row-between">
                          <span className="mono">[{m.citation_code}]</span>
                          <span className="pill">{m.provenance}</span>
                        </div>
                        <strong>{m.title}</strong>
                        <p className="manual-content">{m.content.slice(0, 220)}…</p>
                      </div>
                    ))}
                  </div>
                </details>
              )}
            </>
          )}
        </section>

        {/* SOP Checklist & Two-Click SHA-256 EHS Sign-Off */}
        <section className="card stack-sm">
          <div className="card-header">
            <h2 className="card-title">
              <CheckCircle2 size={15} /> SOP &amp; Two-Click EHS Sign-Off
            </h2>
            <span className={canCertify ? "pill pill-sage" : "pill pill-crimson"}>
              {canCertify ? "Unlocked" : "Interlock Locked"}
            </span>
          </div>

          <div className="stack-sm">
            {(activeScenario?.required_sop_steps || []).map((step) => {
              const resStep = result?.sop_steps.find((s) => s.step_id === step.step_id);
              const isChecked = checkedSteps.includes(step.step_id);
              return (
                <label
                  key={step.step_id}
                  className={`sop-row${
                    resStep?.status === "BLOCKED_HAZARD"
                      ? " sop-row-blocked"
                      : isChecked
                        ? " sop-row-verified"
                        : ""
                  }`}
                >
                  <input
                    type="checkbox"
                    checked={isChecked}
                    disabled={!canCertify}
                    onChange={() => handleToggleStep(step.step_id)}
                  />
                  <div>
                    <div className="item-title">
                      {step.step_id}: {step.title}
                    </div>
                    {resStep && <div className="item-meta">{resStep.status}</div>}
                  </div>
                </label>
              );
            })}
          </div>

          {!canCertify && (
            <div className="notice-box notice-ochre">
              Fail-closed EHS interlock: clear all unresolved CRITICAL hazards (click{" "}
              <strong>Verify Mitigation Frame</strong> on hazard scenarios) before drafting sign-off.
            </div>
          )}

          <div className="grid-2">
            <div>
              <label className="field-label" htmlFor="ehs-tech-id">Technician ID</label>
              <input
                id="ehs-tech-id"
                className="input"
                value={technicianId}
                onChange={(e) => setTechnicianId(e.target.value)}
              />
            </div>
            <div>
              <label className="field-label" htmlFor="ehs-sup-id">Supervisor ID</label>
              <input
                id="ehs-sup-id"
                className="input"
                value={supervisorId}
                onChange={(e) => setSupervisorId(e.target.value)}
              />
            </div>
          </div>

          <div>
            <label className="field-label" htmlFor="ehs-notes">Mitigation &amp; Verification Notes</label>
            <textarea
              id="ehs-notes"
              className="textarea"
              placeholder="LOTO padlock ID, meter reading, torque verified…"
              value={mitigationNotes}
              onChange={(e) => setMitigationNotes(e.target.value)}
            />
          </div>

          <div>
            <label className="field-label" htmlFor="ehs-webhook">Optional CMMS Webhook (HTTPS only)</label>
            <input
              id="ehs-webhook"
              className="input"
              placeholder="https://cmms.enterprise.example/hooks/ehs"
              value={cmmsWebhookUrl}
              onChange={(e) => setCmmsWebhookUrl(e.target.value)}
            />
          </div>

          {ehsError && <div className="notice-box notice-error">{ehsError}</div>}

          <div className="stack-sm">
            {!signoff && (
              <button
                type="button"
                className="btn btn-primary btn-block"
                disabled={ehsBusy || !canCertify || !allStepsChecked}
                onClick={() => void handleCreateDraft()}
              >
                Create EHS Sign-Off Draft
              </button>
            )}

            {signoff && (
              <div className="notice-box stack-sm">
                <div className="row-between">
                  <strong>{signoff.work_order_id}</strong>
                  <span className={signoff.state === "EHS_CERTIFIED" ? "pill pill-sage" : "pill pill-accent"}>
                    {signoff.state}
                  </span>
                </div>
                <div className="mono">SHA-256: {signoff.payload_sha256.slice(0, 20)}…</div>
                {signoff.certificate_id && (
                  <div className="mono">Cert: {signoff.certificate_id}</div>
                )}
              </div>
            )}

            {signoff?.state === "HAZARD_CLEARED_DRAFT" && (
              <button
                type="button"
                className="btn btn-primary btn-block"
                disabled={ehsBusy}
                onClick={() => void handleApproveDraft()}
              >
                Click 1: Approve EHS Sign-Off
              </button>
            )}

            {signoff?.state === "SUPERVISOR_APPROVED" && (
              <button
                type="button"
                className="btn btn-sage btn-block"
                disabled={ehsBusy}
                onClick={() => void handleFinalizeSignoff()}
              >
                Click 2: Finalize &amp; Certify
              </button>
            )}

            {signoff?.state === "EHS_CERTIFIED" && (
              <a
                className="btn btn-sage btn-block"
                href={certificatePdfUrl(signoff.signoff_id)}
                download
              >
                <Download size={14} /> Download EHS PDF Certificate
              </a>
            )}
          </div>
        </section>
      </aside>
    </div>
  );
}
