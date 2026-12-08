import type {
  AccountRiskPrediction,
  AnalysisResult,
  BenchmarksSummaryResponse,
  CSMDraftResponse,
  CTRunRecord,
  DriftReport,
  ExecutionMode,
  IngestUploadResponse,
  LoopStageEvent,
  MetaResponse,
  MetricsValidationResponse,
  PackSummary,
  ReleasesResponse,
  SchemaResponse,
  TierTCOEstimate,
} from "../types/lakehouse";

async function jsonRequest<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(url, init);
  if (!resp.ok) {
    const text = await resp.text();
    let detail = text;
    try {
      const parsed = JSON.parse(text);
      detail = parsed.detail || text;
    } catch {
      // keep raw text
    }
    throw new Error(detail || `HTTP ${resp.status}`);
  }
  return (await resp.json()) as T;
}

export function fetchMeta(): Promise<MetaResponse> {
  return jsonRequest<MetaResponse>("/api/v1/meta");
}

export function fetchPacks(): Promise<PackSummary[]> {
  return jsonRequest<PackSummary[]>("/api/v1/packs");
}

export function fetchPackSchema(
  packId: string,
  options?: { datasetId?: string; mode?: ExecutionMode }
): Promise<SchemaResponse> {
  const params = new URLSearchParams();
  if (options?.datasetId) params.set("dataset_id", options.datasetId);
  if (options?.mode) params.set("mode", options.mode);
  const qs = params.toString() ? `?${params.toString()}` : "";
  return jsonRequest<SchemaResponse>(`/api/v1/packs/${encodeURIComponent(packId)}/schema${qs}`);
}

export function fetchBenchmarksSummary(): Promise<BenchmarksSummaryResponse> {
  return jsonRequest<BenchmarksSummaryResponse>("/api/v1/benchmarks/summary");
}

export function estimateTCO(body: {
  pack_id: string;
  monthly_queries: number;
  synthesis_model: string;
  enable_tier2_governance: boolean;
}): Promise<{ tier1_serverless: TierTCOEstimate; tier2_enterprise: TierTCOEstimate }> {
  return jsonRequest("/api/v1/tco/estimate", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function fetchReleases(): Promise<ReleasesResponse> {
  return jsonRequest<ReleasesResponse>("/api/v1/releases");
}

export function fetchMLOpsAccounts(
  limit: number,
  mode: ExecutionMode
): Promise<{
  source: string;
  model_name: string;
  excluded_protected_features: string[];
  count: number;
  total_arr_at_risk_usd: number;
  accounts: AccountRiskPrediction[];
}> {
  return jsonRequest(`/api/v1/mlops/accounts?limit=${limit}&mode=${mode}`);
}

export function draftCSMSave(body: {
  account: AccountRiskPrediction;
  synthesis_model: string;
  mode: ExecutionMode;
}): Promise<CSMDraftResponse> {
  return jsonRequest<CSMDraftResponse>("/api/v1/mlops/csm-draft", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function fetchDriftReport(severity: number): Promise<DriftReport> {
  return jsonRequest<DriftReport>(`/api/v1/mlops/drift?severity=${severity.toFixed(2)}`);
}

export function triggerCTRetrain(body: {
  drift_psi: number;
  simulate_gate_failure: boolean;
  mode: ExecutionMode;
}): Promise<CTRunRecord> {
  return jsonRequest<CTRunRecord>("/api/v1/mlops/ct/retrain", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function approveCTPromotion(body: {
  ct_run_id: string;
  challenger_sha256: string;
  approved_by: string;
  mode: ExecutionMode;
}): Promise<CTRunRecord> {
  return jsonRequest<CTRunRecord>("/api/v1/mlops/ct/approve", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function promoteCTChallenger(body: {
  ct_run_id: string;
  challenger_sha256: string;
  approval_token: string;
  mode: ExecutionMode;
}): Promise<CTRunRecord> {
  return jsonRequest<CTRunRecord>("/api/v1/mlops/ct/promote", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function fetchCTRuns(): Promise<CTRunRecord[]> {
  return jsonRequest<CTRunRecord[]>("/api/v1/mlops/ct/runs");
}

export function uploadBYODataset(
  file: File,
  options: { loadToBigQuery: boolean; targetTableName?: string; mode: ExecutionMode }
): Promise<IngestUploadResponse> {
  const fd = new FormData();
  fd.append("file", file);
  fd.append("load_to_bigquery", String(options.loadToBigQuery));
  fd.append("target_table_name", options.targetTableName || "");
  fd.append("mode", options.mode);
  return jsonRequest<IngestUploadResponse>("/api/v1/ingest/upload", {
    method: "POST",
    body: fd,
  });
}

export function validateMetricsGlossary(metricsYaml: string): Promise<MetricsValidationResponse> {
  return jsonRequest<MetricsValidationResponse>("/api/v1/ingest/validate-metrics", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ metrics_yaml: metricsYaml }),
  });
}

export async function downloadColabNotebook(
  result: AnalysisResult,
  packTitle: string
): Promise<void> {
  const resp = await fetch("/api/v1/notebook/export", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ result, pack_title: packTitle }),
  });
  if (!resp.ok) {
    throw new Error(`Notebook export failed (HTTP ${resp.status})`);
  }
  const blob = await resp.blob();
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = `acc02_${result.pack_id}_${result.question_id}.ipynb`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

async function consumeSSE(
  url: string,
  body: unknown,
  handlers: {
    onStage?: (ev: LoopStageEvent) => void;
    onResult?: (res: AnalysisResult) => void;
    onComparison?: (cmp: { baseline: AnalysisResult; loop: AnalysisResult }) => void;
    onError?: (msg: string) => void;
  },
  signal?: AbortSignal
): Promise<void> {
  const resp = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
    body: JSON.stringify(body),
    signal,
  });
  if (!resp.ok || !resp.body) {
    const errText = await resp.text();
    let msg = errText || `HTTP ${resp.status}`;
    try {
      msg = JSON.parse(errText).detail || msg;
    } catch {
      // keep raw
    }
    throw new Error(msg);
  }

  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const chunks = buffer.split("\n\n");
    buffer = chunks.pop() ?? "";
    for (const chunk of chunks) {
      const lines = chunk.split("\n");
      let eventType = "message";
      let dataStr = "";
      for (const ln of lines) {
        if (ln.startsWith("event:")) eventType = ln.slice(6).trim();
        if (ln.startsWith("data:")) dataStr += ln.slice(5).trim();
      }
      if (!dataStr) continue;
      const parsed = JSON.parse(dataStr);
      if (eventType === "stage") handlers.onStage?.(parsed as LoopStageEvent);
      if (eventType === "result") handlers.onResult?.(parsed as AnalysisResult);
      if (eventType === "comparison") handlers.onComparison?.(parsed);
      if (eventType === "error") handlers.onError?.(String(parsed.detail || "Stream error"));
    }
  }
}

export function streamAnalysis(
  body: {
    pack_id: string;
    question_id: string;
    question: string;
    engine_id: "adk_self_correcting_loop" | "single_shot_sql_baseline";
    synthesis_model: string;
    judge_model: string | null;
    mode: ExecutionMode;
    dataset_override?: string;
  },
  handlers: {
    onStage?: (ev: LoopStageEvent) => void;
    onResult?: (res: AnalysisResult) => void;
    onError?: (msg: string) => void;
  },
  signal?: AbortSignal
): Promise<void> {
  return consumeSSE("/api/v1/analyze/stream", body, handlers, signal);
}

export function streamComparison(
  body: {
    pack_id: string;
    question_id: string;
    question?: string;
    synthesis_model: string;
    judge_model: string | null;
    mode: ExecutionMode;
    dataset_override?: string;
  },
  handlers: {
    onStage?: (ev: LoopStageEvent) => void;
    onComparison?: (cmp: { baseline: AnalysisResult; loop: AnalysisResult }) => void;
    onError?: (msg: string) => void;
  },
  signal?: AbortSignal
): Promise<void> {
  return consumeSSE("/api/v1/compare/stream", body, handlers, signal);
}
