import type {
  BenchmarkSummary,
  ComparisonPayload,
  DemoMode,
  FieldInspectionResult,
  FieldPackDefinition,
  ManualChunk,
  ManualIngestReport,
  PackSummary,
  ReleasesPayload,
  RuntimeConfig,
  SafetyIncidentRecord,
  SafetyRulesIngestReport,
  StageEvent,
  TCOEstimateRequest,
  TCOEstimateResponse,
  WorkOrderSignOffRecord,
} from "./types";

async function parseError(resp: Response): Promise<string> {
  try {
    const data = (await resp.json()) as { detail?: unknown };
    if (typeof data.detail === "string") return data.detail;
    if (data.detail && typeof data.detail === "object") {
      const obj = data.detail as { message?: string; matched_patterns?: string[] };
      if (obj.message) return obj.message;
      return JSON.stringify(data.detail);
    }
  } catch {
    // ignore JSON parse errors
  }
  return `Request failed (${resp.status})`;
}

async function getJson<T>(url: string): Promise<T> {
  const resp = await fetch(url, { credentials: "same-origin" });
  if (!resp.ok) throw new Error(await parseError(resp));
  return (await resp.json()) as T;
}

async function postJson<T>(url: string, body: unknown): Promise<T> {
  const resp = await fetch(url, {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!resp.ok) throw new Error(await parseError(resp));
  return (await resp.json()) as T;
}

async function streamSSE(
  url: string,
  body: unknown,
  onEvent: (event: string, data: Record<string, unknown>) => void,
  signal?: AbortSignal
): Promise<void> {
  const resp = await fetch(url, {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal,
  });
  if (!resp.ok) {
    throw new Error(await parseError(resp));
  }
  if (!resp.body) {
    throw new Error("Streaming response body is unavailable.");
  }

  const reader = resp.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  const flushBlock = (block: string) => {
    let evName = "message";
    const dataLines: string[] = [];
    for (const rawLine of block.split(/\r?\n/)) {
      if (rawLine.startsWith("event:")) {
        evName = rawLine.slice(6).trim();
      } else if (rawLine.startsWith("data:")) {
        dataLines.push(rawLine.slice(5).trim());
      }
    }
    if (dataLines.length > 0) {
      const parsed = JSON.parse(dataLines.join("\n")) as Record<string, unknown>;
      onEvent(evName, parsed);
    }
  };

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let sepIdx = buffer.indexOf("\n\n");
    while (sepIdx !== -1) {
      const block = buffer.slice(0, sepIdx).trim();
      buffer = buffer.slice(sepIdx + 2);
      if (block) flushBlock(block);
      sepIdx = buffer.indexOf("\n\n");
    }
  }
  if (buffer.trim()) flushBlock(buffer.trim());
}

export const fetchConfig = () => getJson<RuntimeConfig>("/api/v1/config");
export const fetchReleases = () => getJson<ReleasesPayload>("/api/v1/releases");
export const fetchPacks = async (): Promise<PackSummary[]> => {
  const data = await getJson<{ packs: PackSummary[] }>("/api/v1/packs");
  return data.packs;
};
export const fetchPackDetail = (packId: string) =>
  getJson<FieldPackDefinition>(`/api/v1/packs/${encodeURIComponent(packId)}`);

export const packAssetUrl = (packId: string, filename: string) =>
  `/api/v1/packs/${encodeURIComponent(packId)}/assets/${encodeURIComponent(filename)}`;

export function liveWebSocketUrl(packId: string, scenarioId: string, mode: DemoMode): string {
  const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
  const params = new URLSearchParams({ pack_id: packId, mode });
  if (scenarioId) params.set("scenario_id", scenarioId);
  return `${proto}//${window.location.host}/ws/live-session?${params.toString()}`;
}

export async function streamInspection(
  payload: {
    pack_id: string;
    scenario_id: string;
    synthesis_model: string;
    mode: DemoMode;
    use_mitigated?: boolean;
    engine_id?: "adk_live_safety_copilot" | "single_shot_field_assistant";
    technician_utterance?: string;
    frame_b64?: string;
    frame_mime?: "image/jpeg" | "image/png" | "image/webp";
  },
  callbacks: {
    onStage: (ev: StageEvent) => void;
    onResult: (res: FieldInspectionResult, stages: StageEvent[]) => void;
    onError: (msg: string) => void;
  },
  signal?: AbortSignal
): Promise<void> {
  await streamSSE(
    "/api/v1/inspect/stream",
    payload,
    (ev, data) => {
      if (ev === "stage") {
        callbacks.onStage(data as unknown as StageEvent);
      } else if (ev === "result") {
        callbacks.onResult(
          data.result as FieldInspectionResult,
          (data.stages as StageEvent[]) || []
        );
      } else if (ev === "error") {
        callbacks.onError(String(data.detail || "Inspection failed"));
      }
    },
    signal
  );
}

export async function streamComparison(
  payload: {
    pack_id: string;
    scenario_id: string;
    synthesis_model: string;
    judge_model: string;
    mode: DemoMode;
  },
  callbacks: {
    onStage: (ev: StageEvent) => void;
    onComparison: (cmp: ComparisonPayload) => void;
    onError: (msg: string) => void;
  },
  signal?: AbortSignal
): Promise<void> {
  await streamSSE(
    "/api/v1/compare/stream",
    payload,
    (ev, data) => {
      if (ev === "stage") {
        callbacks.onStage(data as unknown as StageEvent);
      } else if (ev === "comparison") {
        callbacks.onComparison(data as unknown as ComparisonPayload);
      } else if (ev === "error") {
        callbacks.onError(String(data.detail || "Comparison failed"));
      }
    },
    signal
  );
}

export const fetchIncidents = async (packId?: string): Promise<SafetyIncidentRecord[]> => {
  const qs = packId ? `?pack_id=${encodeURIComponent(packId)}` : "";
  const data = await getJson<{ incidents: SafetyIncidentRecord[] }>(`/api/v1/ehs/incidents${qs}`);
  return data.incidents;
};

export const fetchSignoffs = async (): Promise<WorkOrderSignOffRecord[]> => {
  const data = await getJson<{ signoffs: WorkOrderSignOffRecord[] }>("/api/v1/ehs/signoffs");
  return data.signoffs;
};

export const createEHSDraft = async (payload: {
  pack_id: string;
  scenario_id: string;
  technician_id: string;
  verified_step_ids: string[];
  unresolved_critical_hazards: number;
  mitigation_notes: string;
}): Promise<WorkOrderSignOffRecord> => {
  const data = await postJson<{ signoff: WorkOrderSignOffRecord }>("/api/v1/ehs/draft", payload);
  return data.signoff;
};

export const approveEHSDraft = async (
  signoffId: string,
  payload: { supervisor_id: string; payload_sha256: string; approval_token: string }
): Promise<WorkOrderSignOffRecord> => {
  const data = await postJson<{ signoff: WorkOrderSignOffRecord }>(
    `/api/v1/ehs/${encodeURIComponent(signoffId)}/approve`,
    payload
  );
  return data.signoff;
};

export const finalizeEHSSignoff = async (
  signoffId: string,
  payload: { payload_sha256: string; approval_token: string; cmms_webhook_url: string }
): Promise<WorkOrderSignOffRecord> => {
  const data = await postJson<{ signoff: WorkOrderSignOffRecord }>(
    `/api/v1/ehs/${encodeURIComponent(signoffId)}/finalize`,
    payload
  );
  return data.signoff;
};

export const certificatePdfUrl = (signoffId: string) =>
  `/api/v1/ehs/${encodeURIComponent(signoffId)}/certificate.pdf`;

export const uploadManual = async (
  packId: string,
  file: File,
  citationPrefix: string,
  mode: DemoMode
): Promise<ManualIngestReport> => {
  const form = new FormData();
  form.append("pack_id", packId);
  form.append("citation_prefix", citationPrefix);
  form.append("mode", mode);
  form.append("file", file);
  const resp = await fetch("/api/v1/ingest/manual", {
    method: "POST",
    credentials: "same-origin",
    body: form,
  });
  if (!resp.ok) throw new Error(await parseError(resp));
  const data = (await resp.json()) as { report: ManualIngestReport };
  return data.report;
};

export const uploadSafetyRules = async (
  packId: string,
  file: File,
  mode: DemoMode
): Promise<SafetyRulesIngestReport> => {
  const form = new FormData();
  form.append("pack_id", packId);
  form.append("mode", mode);
  form.append("file", file);
  const resp = await fetch("/api/v1/ingest/safety-rules", {
    method: "POST",
    credentials: "same-origin",
    body: form,
  });
  if (!resp.ok) throw new Error(await parseError(resp));
  const data = (await resp.json()) as { report: SafetyRulesIngestReport };
  return data.report;
};

export const searchManuals = (packId: string, query: string, mode: DemoMode) =>
  getJson<{ pack_id: string; query: string; retrieval_mode: string; results: ManualChunk[] }>(
    `/api/v1/manuals/${encodeURIComponent(packId)}/search?q=${encodeURIComponent(query)}&top_k=5&mode=${encodeURIComponent(mode)}`
  );

export const fetchBenchmarksSummary = () => getJson<BenchmarkSummary>("/api/v1/benchmarks/summary");
export const estimateTCO = (req: TCOEstimateRequest) =>
  postJson<TCOEstimateResponse>("/api/v1/tco/estimate", req);
