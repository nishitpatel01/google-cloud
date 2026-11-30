/** Typed REST & Server-Sent Events (SSE) client for ACC-04 Operations & Incident War Room. */

import type {
  ApprovalRecordResponse,
  BenchmarksSummaryResponse,
  ComparePayload,
  DryRunPreviewResponse,
  EngineId,
  IncidentDetailResponse,
  IncidentVerdict,
  IngestUploadResponse,
  InvestigationEnvelope,
  MCPRegistryResponse,
  MetaResponse,
  PackSummary,
  ReleasesResponse,
  SagaExecutionResponse,
  StageEvent,
  TierTCOEstimate,
} from "../types/warroom";

async function jsonFetch<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(url, init);
  if (!resp.ok) {
    let detail = `HTTP ${resp.status}`;
    try {
      const body = (await resp.json()) as { detail?: string };
      if (body.detail) detail = body.detail;
    } catch {
      // Keep status text
    }
    throw new Error(detail);
  }
  return (await resp.json()) as T;
}

export async function fetchMeta(): Promise<MetaResponse> {
  return jsonFetch<MetaResponse>("/api/v1/meta");
}

export async function fetchPacks(): Promise<PackSummary[]> {
  const data = await jsonFetch<{ packs: PackSummary[] }>("/api/v1/packs");
  return data.packs;
}

export async function fetchIncidentDetail(
  packId: string,
  incidentId: string
): Promise<IncidentDetailResponse> {
  return jsonFetch<IncidentDetailResponse>(
    `/api/v1/packs/${encodeURIComponent(packId)}/incidents/${encodeURIComponent(incidentId)}`
  );
}

export async function fetchMCPRegistry(): Promise<MCPRegistryResponse> {
  return jsonFetch<MCPRegistryResponse>("/api/v1/mcp/registry");
}

export async function validateMCPUrl(
  url: string
): Promise<{ valid: boolean; url: string; reason: string }> {
  return jsonFetch("/api/v1/mcp/validate-url", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ url }),
  });
}

export async function fetchBenchmarksSummary(): Promise<BenchmarksSummaryResponse> {
  return jsonFetch<BenchmarksSummaryResponse>("/api/v1/benchmarks/summary");
}

export async function fetchReleases(): Promise<ReleasesResponse> {
  return jsonFetch<ReleasesResponse>("/api/v1/releases");
}

export async function estimateTCO(params: {
  pack_id: string;
  monthly_alerts: number;
  synthesis_model: string;
  enable_tier2_connectors: boolean;
}): Promise<{
  tier1_serverless: TierTCOEstimate;
  tier2_enterprise: TierTCOEstimate;
}> {
  return jsonFetch("/api/v1/tco/estimate", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  });
}

export async function previewRemediation(params: {
  pack_id: string;
  incident_id: string;
  option_id: string;
  verdict: IncidentVerdict;
}): Promise<DryRunPreviewResponse> {
  return jsonFetch("/api/v1/remediate/preview", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  });
}

export async function approveRemediation(params: {
  pack_id: string;
  incident_id: string;
  option_id: string;
  verdict: IncidentVerdict;
  idempotency_key: string;
  approver_identity: string;
  mode: "replay" | "live";
}): Promise<ApprovalRecordResponse> {
  return jsonFetch("/api/v1/remediate/approve", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  });
}

export async function executeRemediation(params: {
  pack_id: string;
  incident_id: string;
  option_id: string;
  approval_token: string;
  idempotency_key: string;
  dry_run: boolean;
  simulate_step2_failure: boolean;
  mode: "replay" | "live";
}): Promise<SagaExecutionResponse> {
  return jsonFetch("/api/v1/remediate/execute", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  });
}

export async function uploadBYOLogs(params: {
  file: File;
  packId: string;
  incidentId?: string;
  commitToBigQuery: boolean;
  mode: "replay" | "live";
}): Promise<IngestUploadResponse> {
  const form = new FormData();
  form.append("file", params.file);
  form.append("pack_id", params.packId);
  if (params.incidentId?.trim()) {
    form.append("incident_id", params.incidentId.trim());
  }
  form.append("commit_to_bigquery", String(params.commitToBigQuery));
  form.append("mode", params.mode);
  return jsonFetch<IngestUploadResponse>("/api/v1/ingest/upload", {
    method: "POST",
    body: form,
  });
}

async function consumeSSE<TResult>(
  url: string,
  body: Record<string, unknown>,
  handlers: {
    onStage: (ev: StageEvent) => void;
    onResult: (payload: TResult) => void;
    onError: (msg: string) => void;
    signal?: AbortSignal;
  }
): Promise<void> {
  const resp = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal: handlers.signal,
  });

  if (!resp.ok) {
    let msg = `HTTP ${resp.status}`;
    try {
      const errBody = (await resp.json()) as { detail?: string };
      if (errBody.detail) msg = errBody.detail;
    } catch {
      // Keep status
    }
    handlers.onError(msg);
    return;
  }

  const reader = resp.body?.getReader();
  if (!reader) {
    handlers.onError("Streaming response unavailable.");
    return;
  }

  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    const frames = buffer.split("\n\n");
    buffer = frames.pop() ?? "";

    for (const frame of frames) {
      const lines = frame.split("\n");
      let eventName = "message";
      let dataStr = "";
      for (const line of lines) {
        if (line.startsWith("event:")) eventName = line.slice(6).trim();
        else if (line.startsWith("data:")) dataStr += line.slice(5).trim();
      }
      if (!dataStr) continue;
      const parsed = JSON.parse(dataStr);
      if (eventName === "stage") {
        handlers.onStage(parsed as StageEvent);
      } else if (eventName === "result") {
        handlers.onResult(parsed as TResult);
      } else if (eventName === "error") {
        handlers.onError(String(parsed.message ?? "Investigation failed."));
      }
    }
  }
}

export async function streamInvestigation(
  req: {
    pack_id: string;
    incident_id: string;
    engine_id: EngineId;
    synthesis_model: string;
    judge_model: string | null;
    mode: "replay" | "live";
  },
  handlers: {
    onStage: (ev: StageEvent) => void;
    onResult: (payload: InvestigationEnvelope) => void;
    onError: (msg: string) => void;
    signal?: AbortSignal;
  }
): Promise<void> {
  return consumeSSE<InvestigationEnvelope>("/api/v1/investigate/stream", req, handlers);
}

export async function streamCompare(
  req: {
    pack_id: string;
    incident_id: string;
    synthesis_model: string;
    judge_model: string | null;
    mode: "replay" | "live";
  },
  handlers: {
    onStage: (ev: StageEvent) => void;
    onResult: (payload: ComparePayload) => void;
    onError: (msg: string) => void;
    signal?: AbortSignal;
  }
): Promise<void> {
  return consumeSSE<ComparePayload>("/api/v1/compare/stream", req, handlers);
}
