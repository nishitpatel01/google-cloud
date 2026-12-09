import type {
  AppConfigResponse,
  BenchmarkSummaryResponse,
  BYOUploadResponse,
  CoachTurnEvaluation,
  ComparisonPayload,
  DemoMode,
  HandoffLedgerRecord,
  LearnerMasterySummary,
  PackDetail,
  PackSummary,
  ReleasesResponse,
  ReplaySpeed,
  StageEvent,
  SupportResult,
  TCOEstimateResponse,
  TeamHeatmapResponse,
} from "../types/api";

async function apiJson<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(url, init);
  if (!resp.ok) {
    let detail = `HTTP ${resp.status}`;
    try {
      const errBody = (await resp.json()) as { detail?: string };
      if (errBody.detail) detail = errBody.detail;
    } catch {
      // Ignore parse failures
    }
    throw new Error(detail);
  }
  return (await resp.json()) as T;
}

export function fetchConfig(): Promise<AppConfigResponse> {
  return apiJson<AppConfigResponse>("/api/v1/config");
}

export async function fetchPacks(): Promise<PackSummary[]> {
  const data = await apiJson<{ packs: PackSummary[] }>("/api/v1/packs");
  return data.packs;
}

export function fetchPackDetail(packId: string): Promise<PackDetail> {
  return apiJson<PackDetail>(`/api/v1/packs/${encodeURIComponent(packId)}`);
}

export function fetchHeatmap(packId: string): Promise<TeamHeatmapResponse> {
  return apiJson<TeamHeatmapResponse>(`/api/v1/coach/${encodeURIComponent(packId)}/heatmap`);
}

export function evaluateCoach(payload: {
  pack_id: string;
  scenario_id: string;
  learner_id: string;
  learner_answer: string;
  synthesis_model: string;
  mode: DemoMode;
}): Promise<{
  evaluation: CoachTurnEvaluation;
  learner: LearnerMasterySummary;
  heatmap: TeamHeatmapResponse;
}> {
  return apiJson("/api/v1/coach/evaluate", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function reviewHandoff(
  handoffId: string,
  payload: {
    rep_reply_text: string;
    crm_wrapup_note: string;
    crm_category?: string;
    crm_priority?: "P1" | "P2" | "P3";
    live: boolean;
  }
): Promise<HandoffLedgerRecord> {
  return apiJson(`/api/v1/handoff/${encodeURIComponent(handoffId)}/review`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function approveHandoff(
  handoffId: string,
  payload: { payload_sha256: string; approved_by: string; live: boolean }
): Promise<HandoffLedgerRecord> {
  return apiJson(`/api/v1/handoff/${encodeURIComponent(handoffId)}/approve`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function executeHandoff(
  handoffId: string,
  payload: {
    payload_sha256: string;
    approval_token: string;
    webhook_url?: string;
    live: boolean;
  }
): Promise<HandoffLedgerRecord> {
  return apiJson(`/api/v1/handoff/${encodeURIComponent(handoffId)}/execute`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function fetchBenchmarks(): Promise<BenchmarkSummaryResponse> {
  return apiJson<BenchmarkSummaryResponse>("/api/v1/benchmarks/summary");
}

export function estimateTCO(payload: {
  monthly_sessions: number;
  synthesis_model: string;
  manual_ticket_cost_usd: number;
  deflection_rate: number;
  aht_reduction_rate: number;
  vision_share: number;
  enable_tier2_ccai: boolean;
}): Promise<TCOEstimateResponse> {
  return apiJson<TCOEstimateResponse>("/api/v1/tco/estimate", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function fetchReleases(): Promise<ReleasesResponse> {
  return apiJson<ReleasesResponse>("/api/v1/releases");
}

export function fetchBYOChunks(packId?: string): Promise<{
  chunks: Array<{
    chunk_id: string;
    pack_id: string;
    doc_title: string;
    section: string;
    topic: string;
    content: string;
    keywords: string[];
    data_origin: string;
  }>;
}> {
  const qs = packId ? `?pack_id=${encodeURIComponent(packId)}` : "";
  return apiJson(`/api/v1/ingest/chunks${qs}`);
}

export function uploadBYOFile(
  packId: string,
  topic: string,
  mode: DemoMode,
  file: File
): Promise<BYOUploadResponse> {
  const form = new FormData();
  form.append("pack_id", packId);
  form.append("topic", topic);
  form.append("mode", mode);
  form.append("file", file);
  return apiJson<BYOUploadResponse>("/api/v1/ingest/upload", {
    method: "POST",
    body: form,
  });
}

export function deleteBYOChunk(chunkId: string): Promise<{ deleted: boolean; chunk_id: string }> {
  return apiJson(`/api/v1/ingest/chunks/${encodeURIComponent(chunkId)}`, {
    method: "DELETE",
  });
}

async function consumeSSEStream(
  url: string,
  body: Record<string, unknown>,
  handlers: {
    onStage?: (stage: StageEvent) => void;
    onEvent: (eventName: string, data: unknown) => void;
  },
  signal?: AbortSignal
): Promise<void> {
  const resp = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal,
  });
  if (!resp.ok) {
    let detail = `HTTP ${resp.status}`;
    try {
      const parsed = (await resp.json()) as { detail?: string };
      if (parsed.detail) detail = parsed.detail;
    } catch {
      // Ignore non-JSON errors
    }
    throw new Error(detail);
  }
  const reader = resp.body?.getReader();
  if (!reader) throw new Error("Streaming response body unavailable.");

  const decoder = new TextDecoder();
  let buffer = "";
  let currentEvent = "message";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const lines = buffer.split("\n");
    buffer = lines.pop() ?? "";

    for (const rawLine of lines) {
      const line = rawLine.trimEnd();
      if (!line) {
        currentEvent = "message";
        continue;
      }
      if (line.startsWith("event:")) {
        currentEvent = line.slice(6).trim();
      } else if (line.startsWith("data:")) {
        const rawJson = line.slice(5).trim();
        if (!rawJson) continue;
        const parsed = JSON.parse(rawJson) as unknown;
        if (currentEvent === "stage" && handlers.onStage) {
          handlers.onStage(parsed as StageEvent);
        } else {
          handlers.onEvent(currentEvent, parsed);
        }
      }
    }
  }
}

export async function streamSupportTicket(
  payload: {
    pack_id: string;
    ticket_id: string;
    customer_message: string;
    synthesis_model: string;
    mode: DemoMode;
    speed: ReplaySpeed;
    image_asset?: string;
    image_base64?: string;
    image_filename?: string;
    image_mime?: string;
  },
  callbacks: {
    onStage: (stage: StageEvent) => void;
    onResult: (result: SupportResult) => void;
    onError: (message: string) => void;
  },
  signal?: AbortSignal
): Promise<void> {
  await consumeSSEStream(
    "/api/v1/support/stream",
    payload,
    {
      onStage: callbacks.onStage,
      onEvent: (name, data) => {
        if (name === "result") callbacks.onResult(data as SupportResult);
        if (name === "error") {
          callbacks.onError((data as { detail?: string }).detail || "Stream error");
        }
      },
    },
    signal
  );
}

export async function streamCompareTicket(
  payload: {
    pack_id: string;
    ticket_id: string;
    customer_message: string;
    synthesis_model: string;
    judge_model: string;
    mode: DemoMode;
    speed: ReplaySpeed;
    image_asset?: string;
  },
  callbacks: {
    onStage: (stage: StageEvent) => void;
    onComparison: (cmp: ComparisonPayload) => void;
    onError: (message: string) => void;
  },
  signal?: AbortSignal
): Promise<void> {
  await consumeSSEStream(
    "/api/v1/compare/stream",
    payload,
    {
      onStage: callbacks.onStage,
      onEvent: (name, data) => {
        if (name === "comparison") callbacks.onComparison(data as ComparisonPayload);
        if (name === "error") {
          callbacks.onError((data as { detail?: string }).detail || "Comparison stream error");
        }
      },
    },
    signal
  );
}
