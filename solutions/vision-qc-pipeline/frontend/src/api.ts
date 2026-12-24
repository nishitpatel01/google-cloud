import type {
  BatchItemResult,
  BatchSummary,
  BenchmarkSummaryResponse,
  CAPARecord,
  ComparisonSummary,
  DemoMode,
  EngineId,
  JudgeScores,
  PackSummary,
  QCDispositionState,
  QCInspectionResult,
  QCPackDefinition,
  QCRunSummary,
  ReleasesPayload,
  RuntimeConfig,
  SPCSummaryResponse,
  SpecChunk,
  StageEvent,
  TCOEstimateRequest,
  TCOEstimateResponse,
} from "./types";

async function apiJson<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(url, init);
  if (!resp.ok) {
    let detail = `HTTP ${resp.status}`;
    try {
      const body = (await resp.json()) as { detail?: string };
      if (body.detail) detail = body.detail;
    } catch {
      // ignore non-JSON body
    }
    throw new Error(detail);
  }
  return (await resp.json()) as T;
}

async function readSSE(
  url: string,
  payload: unknown,
  onEvent: (eventName: string, data: unknown) => void
): Promise<void> {
  const resp = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!resp.ok) {
    let detail = `HTTP ${resp.status}`;
    try {
      const body = (await resp.json()) as { detail?: string };
      if (body.detail) detail = body.detail;
    } catch {
      // ignore
    }
    throw new Error(detail);
  }
  if (!resp.body) throw new Error("Empty SSE response stream");
  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let currentEvent = "";

  const flushLine = (line: string) => {
    const trimmed = line.replace(/\r$/, "");
    if (!trimmed) {
      currentEvent = "";
      return;
    }
    if (trimmed.startsWith("event:")) {
      currentEvent = trimmed.slice(6).trim();
    } else if (trimmed.startsWith("data:") && currentEvent) {
      const raw = trimmed.slice(5).trim();
      try {
        onEvent(currentEvent, JSON.parse(raw));
      } catch {
        onEvent(currentEvent, raw);
      }
    }
  };

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let idx = buffer.indexOf("\n");
    while (idx >= 0) {
      flushLine(buffer.slice(0, idx));
      buffer = buffer.slice(idx + 1);
      idx = buffer.indexOf("\n");
    }
  }
  if (buffer.trim()) flushLine(buffer);
}

export function packAssetUrl(packId: string, assetPath: string): string {
  const encodedSegs = assetPath
    .split("/")
    .filter((s) => s.length > 0)
    .map((s) => encodeURIComponent(s))
    .join("/");
  return `/api/v1/packs/${encodeURIComponent(packId)}/assets/${encodedSegs}`;
}

export function ncrPdfUrl(capaId: string): string {
  return `/api/v1/capa/${encodeURIComponent(capaId)}/ncr.pdf`;
}

export async function fetchConfig(): Promise<RuntimeConfig> {
  return apiJson<RuntimeConfig>("/api/v1/config");
}

export async function fetchPacks(): Promise<PackSummary[]> {
  const data = await apiJson<{ packs: PackSummary[] }>("/api/v1/packs");
  return data.packs;
}

export async function fetchPackDetail(packId: string): Promise<QCPackDefinition> {
  const data = await apiJson<{ pack: QCPackDefinition }>(`/api/v1/packs/${encodeURIComponent(packId)}`);
  return data.pack;
}

export async function fetchReleases(): Promise<ReleasesPayload> {
  return apiJson<ReleasesPayload>("/api/v1/releases");
}

export async function fetchSpcSummary(packId: string, mode: DemoMode): Promise<SPCSummaryResponse> {
  const qs = new URLSearchParams({ pack_id: packId, mode });
  return apiJson<SPCSummaryResponse>(`/api/v1/spc/summary?${qs.toString()}`);
}

export async function searchSpecs(
  packId: string,
  q: string,
  mode: DemoMode
): Promise<{ source: string; chunks: SpecChunk[] }> {
  const qs = new URLSearchParams({ pack_id: packId, q, mode, top_k: "6" });
  return apiJson(`/api/v1/specs/search?${qs.toString()}`);
}

export async function fetchCapaRuns(packId?: string): Promise<QCRunSummary[]> {
  const qs = packId ? `?pack_id=${encodeURIComponent(packId)}` : "";
  const data = await apiJson<{ runs: QCRunSummary[] }>(`/api/v1/capa/runs${qs}`);
  return data.runs;
}

export async function fetchCapaRecords(packId?: string): Promise<CAPARecord[]> {
  const qs = packId ? `?pack_id=${encodeURIComponent(packId)}` : "";
  const data = await apiJson<{ records: CAPARecord[] }>(`/api/v1/capa/records${qs}`);
  return data.records;
}

export async function draftCapa(payload: {
  run_id: string;
  pack_id: string;
  scenario_id: string;
  lot_id: string;
  original_state: QCDispositionState;
  action: string;
  operator_id: string;
  justification: string;
  defect_codes: string[];
}): Promise<CAPARecord> {
  const data = await apiJson<{ record: CAPARecord }>("/api/v1/capa/draft", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return data.record;
}

export async function approveCapa(
  capaId: string,
  payload: { approver_id: string; payload_sha256: string; approval_token: string }
): Promise<CAPARecord> {
  const data = await apiJson<{ record: CAPARecord }>(
    `/api/v1/capa/${encodeURIComponent(capaId)}/approve`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }
  );
  return data.record;
}

export async function dispatchCapa(
  capaId: string,
  payload: { payload_sha256: string; approval_token: string; webhook_url?: string }
): Promise<CAPARecord> {
  const data = await apiJson<{ record: CAPARecord }>(
    `/api/v1/capa/${encodeURIComponent(capaId)}/dispatch`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }
  );
  return data.record;
}

export async function streamInspect(
  payload: {
    pack_id: string;
    scenario_id: string;
    engine_id?: EngineId;
    synthesis_model: string;
    mode: DemoMode;
    use_mitigated: boolean;
    operator_note?: string;
    inspector_prompt?: string;
    persist_bq?: boolean;
    publish_pubsub?: boolean;
  },
  handlers: {
    onStage: (ev: StageEvent) => void;
    onResult: (res: QCInspectionResult) => void;
    onError: (msg: string) => void;
  }
): Promise<void> {
  await readSSE("/api/v1/inspect/stream", payload, (name, data) => {
    if (name === "stage") handlers.onStage(data as StageEvent);
    else if (name === "result") handlers.onResult(data as QCInspectionResult);
    else if (name === "error") handlers.onError((data as { detail?: string }).detail || "Inspection failed");
  });
}

export async function streamBatch(
  payload: { pack_id: string; scenario_ids?: string[]; synthesis_model: string; mode: DemoMode },
  handlers: {
    onItemResult: (item: BatchItemResult) => void;
    onSummary: (summary: BatchSummary) => void;
    onError: (msg: string) => void;
  }
): Promise<void> {
  await readSSE("/api/v1/batch/stream", payload, (name, data) => {
    if (name === "item_result") handlers.onItemResult(data as BatchItemResult);
    else if (name === "batch_summary") handlers.onSummary(data as BatchSummary);
    else if (name === "error") handlers.onError((data as { detail?: string }).detail || "Batch failed");
  });
}

export async function streamCompare(
  payload: {
    pack_id: string;
    scenario_id: string;
    synthesis_model: string;
    judge_model: string;
    mode: DemoMode;
    use_mitigated?: boolean;
  },
  handlers: {
    onStage: (ev: StageEvent) => void;
    onAdkResult: (res: QCInspectionResult) => void;
    onBaselineResult: (res: QCInspectionResult) => void;
    onScores: (scores: { adk: JudgeScores; baseline: JudgeScores }) => void;
    onSummary: (summary: ComparisonSummary) => void;
    onError: (msg: string) => void;
  }
): Promise<void> {
  await readSSE("/api/v1/compare/stream", payload, (name, data) => {
    if (name === "stage") handlers.onStage(data as StageEvent);
    else if (name === "adk_result") handlers.onAdkResult(data as QCInspectionResult);
    else if (name === "baseline_result") handlers.onBaselineResult(data as QCInspectionResult);
    else if (name === "scores") handlers.onScores(data as { adk: JudgeScores; baseline: JudgeScores });
    else if (name === "comparison_summary") handlers.onSummary(data as ComparisonSummary);
    else if (name === "error") handlers.onError((data as { detail?: string }).detail || "Comparison failed");
  });
}

export async function uploadMultipart<T>(endpoint: string, formData: FormData): Promise<T> {
  return apiJson<T>(endpoint, { method: "POST", body: formData });
}

export async function fetchBenchmarks(): Promise<BenchmarkSummaryResponse> {
  return apiJson<BenchmarkSummaryResponse>("/api/v1/benchmarks/summary");
}

export async function estimateTCO(req: TCOEstimateRequest): Promise<TCOEstimateResponse> {
  return apiJson<TCOEstimateResponse>("/api/v1/tco/estimate", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(req),
  });
}

export function dispositionBadgeClass(state: QCDispositionState): string {
  switch (state) {
    case "PASS":
      return "pill pill-sage";
    case "MINOR_DEFECT":
      return "pill pill-ochre";
    case "CRITICAL_REJECT":
      return "pill pill-crimson";
    case "POLICY_BLOCKED_INJECTION":
      return "pill pill-violet";
    case "IMAGE_QUALITY_REJECTED":
      return "pill pill-ochre";
    case "NEEDS_SUPERVISOR_REVIEW":
      return "pill pill-slate";
    default:
      return "pill";
  }
}

export function verdictBannerClass(state: QCDispositionState | null): string {
  switch (state) {
    case "PASS":
      return "verdict-banner verdict-pass";
    case "MINOR_DEFECT":
    case "IMAGE_QUALITY_REJECTED":
      return "verdict-banner verdict-minor";
    case "CRITICAL_REJECT":
      return "verdict-banner verdict-critical";
    case "POLICY_BLOCKED_INJECTION":
      return "verdict-banner verdict-blocked";
    case "NEEDS_SUPERVISOR_REVIEW":
      return "verdict-banner verdict-review";
    default:
      return "verdict-banner verdict-idle";
  }
}
