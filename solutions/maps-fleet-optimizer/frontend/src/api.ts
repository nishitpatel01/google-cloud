import type {
  BenchmarkSummaryResponse,
  ComparisonSummary,
  DemoMode,
  DispatchOptimizationResult,
  DispatchPublishRecord,
  DispatchRunSummary,
  FleetPackDefinition,
  JudgeScores,
  PackSummary,
  PolicyChunk,
  ReleasesPayload,
  RuntimeConfig,
  StageEvent,
  TCOEstimateRequest,
  TCOEstimateResponse,
  VehicleRoutePlan,
  VisitStop,
} from "./types";

async function apiJson<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(url, init);
  if (!resp.ok) {
    let detail = `HTTP ${resp.status}`;
    try {
      const body = (await resp.json()) as { detail?: string };
      if (body.detail) detail = body.detail;
    } catch {
      // ignore non-JSON error body
    }
    throw new Error(detail);
  }
  return (await resp.json()) as T;
}

export async function fetchConfig(): Promise<RuntimeConfig> {
  return apiJson<RuntimeConfig>("/api/v1/config");
}

export async function fetchPacks(): Promise<PackSummary[]> {
  const data = await apiJson<{ packs: PackSummary[] }>("/api/v1/packs");
  return data.packs;
}

export async function fetchPackDetail(packId: string): Promise<FleetPackDefinition> {
  return apiJson<FleetPackDefinition>(`/api/v1/packs/${encodeURIComponent(packId)}`);
}

export async function fetchReleases(): Promise<ReleasesPayload> {
  return apiJson<ReleasesPayload>("/api/v1/releases");
}

export async function fetchDispatchRuns(packId?: string): Promise<DispatchRunSummary[]> {
  const qs = packId ? `?pack_id=${encodeURIComponent(packId)}` : "";
  const data = await apiJson<{ runs: DispatchRunSummary[] }>(`/api/v1/dispatch/runs${qs}`);
  return data.runs;
}

export async function fetchDispatchRecords(packId?: string): Promise<DispatchPublishRecord[]> {
  const qs = packId ? `?pack_id=${encodeURIComponent(packId)}` : "";
  const data = await apiJson<{ records: DispatchPublishRecord[] }>(`/api/v1/dispatch/records${qs}`);
  return data.records;
}

export async function fetchBenchmarks(): Promise<BenchmarkSummaryResponse> {
  return apiJson<BenchmarkSummaryResponse>("/api/v1/benchmarks/summary");
}

export async function estimateTCO(
  req: TCOEstimateRequest
): Promise<{ estimate: TCOEstimateResponse; matrix: TCOEstimateResponse[] }> {
  return apiJson("/api/v1/tco/estimate", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(req),
  });
}

export async function searchPolicies(
  packId: string,
  q: string,
  mode: DemoMode
): Promise<{ source: string; results: PolicyChunk[] }> {
  const qs = new URLSearchParams({ pack_id: packId, q, mode, top_k: "6" });
  return apiJson(`/api/v1/policies/search?${qs.toString()}`);
}

export async function searchPlaces(
  packId: string,
  q: string,
  mode: DemoMode
): Promise<{
  source: string;
  results: Array<{ title: string; uri: string; place_id: string; source: string; address?: string }>;
}> {
  const qs = new URLSearchParams({ pack_id: packId, q, mode, page_size: "5" });
  return apiJson(`/api/v1/places/search?${qs.toString()}`);
}

export async function draftDispatchPlan(payload: {
  run_id: string;
  pack_id: string;
  scenario_id: string;
  dispatcher_id: string;
  routes: VehicleRoutePlan[];
  violation_count: number;
  dispatcher_notes: string;
}): Promise<DispatchPublishRecord> {
  const data = await apiJson<{ record: DispatchPublishRecord }>("/api/v1/dispatch/draft", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return data.record;
}

export async function approveDispatchPlan(
  publishId: string,
  payload: { approver_id: string; payload_sha256: string; approval_token: string }
): Promise<DispatchPublishRecord> {
  const data = await apiJson<{ record: DispatchPublishRecord }>(
    `/api/v1/dispatch/${encodeURIComponent(publishId)}/approve`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }
  );
  return data.record;
}

export async function publishDispatchPlan(
  publishId: string,
  payload: { payload_sha256: string; approval_token: string; webhook_url: string }
): Promise<DispatchPublishRecord> {
  const data = await apiJson<{ record: DispatchPublishRecord }>(
    `/api/v1/dispatch/${encodeURIComponent(publishId)}/publish`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }
  );
  return data.record;
}

export async function uploadIngestFile(
  endpoint: "technicians" | "stops" | "dispatch-rules" | "policy",
  packId: string,
  file: File,
  mode: DemoMode,
  citationPrefix?: string
): Promise<Record<string, unknown>> {
  const fd = new FormData();
  fd.append("pack_id", packId);
  fd.append("file", file);
  fd.append("mode", mode);
  if (citationPrefix) fd.append("citation_prefix", citationPrefix);
  const data = await apiJson<{ report: Record<string, unknown> }>(`/api/v1/ingest/${endpoint}`, {
    method: "POST",
    body: fd,
  });
  return data.report;
}

async function consumeSSE(
  url: string,
  body: unknown,
  onEvent: (event: string, data: unknown) => void,
  signal?: AbortSignal
): Promise<void> {
  const resp = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
    body: JSON.stringify(body),
    signal,
  });
  if (!resp.ok || !resp.body) {
    let detail = `HTTP ${resp.status}`;
    try {
      const err = (await resp.json()) as { detail?: string };
      if (err.detail) detail = err.detail;
    } catch {
      // ignore
    }
    throw new Error(detail);
  }
  const reader = resp.body.getReader();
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
        const jsonStr = line.slice(5).trim();
        try {
          onEvent(currentEvent, JSON.parse(jsonStr));
        } catch {
          // skip malformed SSE chunk
        }
      }
    }
  }
}

export async function streamOptimize(
  payload: {
    pack_id: string;
    scenario_id: string;
    synthesis_model: string;
    mode: DemoMode;
    dispatcher_prompt?: string;
    dispatch_note?: string;
    traffic_multiplier?: number;
    extra_stop?: VisitStop;
  },
  handlers: {
    onStage: (ev: StageEvent) => void;
    onResult: (res: DispatchOptimizationResult) => void;
    onError: (detail: string) => void;
  },
  signal?: AbortSignal
): Promise<void> {
  await consumeSSE(
    "/api/v1/optimize/stream",
    payload,
    (event, data) => {
      if (event === "stage") handlers.onStage(data as StageEvent);
      else if (event === "result") handlers.onResult(data as DispatchOptimizationResult);
      else if (event === "error") {
        const err = data as { detail?: string };
        handlers.onError(err.detail || "Optimization failed");
      }
    },
    signal
  );
}

export async function streamCompare(
  payload: {
    pack_id: string;
    scenario_id: string;
    synthesis_model: string;
    judge_model: string;
    mode: DemoMode;
  },
  handlers: {
    onStage: (ev: StageEvent) => void;
    onAdkResult: (res: DispatchOptimizationResult) => void;
    onBaselineResult: (res: DispatchOptimizationResult) => void;
    onScores: (scores: { adk: JudgeScores; baseline: JudgeScores }) => void;
    onSummary: (summary: ComparisonSummary) => void;
    onError: (detail: string) => void;
  },
  signal?: AbortSignal
): Promise<void> {
  await consumeSSE(
    "/api/v1/compare/stream",
    payload,
    (event, data) => {
      if (event === "stage") handlers.onStage(data as StageEvent);
      else if (event === "adk_result") handlers.onAdkResult(data as DispatchOptimizationResult);
      else if (event === "baseline_result") handlers.onBaselineResult(data as DispatchOptimizationResult);
      else if (event === "scores") handlers.onScores(data as { adk: JudgeScores; baseline: JudgeScores });
      else if (event === "comparison_summary") handlers.onSummary(data as ComparisonSummary);
      else if (event === "error") {
        const err = data as { detail?: string };
        handlers.onError(err.detail || "Comparison failed");
      }
    },
    signal
  );
}
