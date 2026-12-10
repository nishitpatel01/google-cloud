import type {
  AdjudicationRunResult,
  AppConfig,
  BenchmarkSummary,
  CompareCompletePayload,
  ExecutionMode,
  GoldenCorrectionRecord,
  HITLDecisionRecord,
  PackSummary,
  ParetoPoint,
  ReleaseNote,
  SFTJobRecord,
  SFTStatusResponse,
  StageEvent,
  TCOEstimate,
} from "./types";

async function jsonFetch<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(url, init);
  if (!resp.ok) {
    let detail = `HTTP ${resp.status}`;
    try {
      const err = (await resp.json()) as { detail?: string };
      if (err.detail) detail = err.detail;
    } catch {
      /* ignore parse error */
    }
    throw new Error(detail);
  }
  return (await resp.json()) as T;
}

export async function fetchConfig(): Promise<AppConfig> {
  return jsonFetch<AppConfig>("/api/v1/config");
}

export async function fetchPacks(): Promise<PackSummary[]> {
  const data = await jsonFetch<{ packs: PackSummary[] }>("/api/v1/packs");
  return data.packs;
}

export async function fetchReleases(): Promise<ReleaseNote[]> {
  const data = await jsonFetch<{ releases: ReleaseNote[] }>("/api/v1/releases");
  return data.releases;
}

export async function fetchBenchmarks(): Promise<BenchmarkSummary> {
  return jsonFetch<BenchmarkSummary>("/api/v1/benchmarks/summary");
}

export async function fetchSFTStatus(packId?: string): Promise<SFTStatusResponse> {
  const q = packId ? `?pack_id=${encodeURIComponent(packId)}` : "";
  return jsonFetch<SFTStatusResponse>(`/api/v1/sft/status${q}`);
}

export async function exportSFTJsonl(packId: string): Promise<{
  job: SFTJobRecord;
  uploaded_live_gcs: boolean;
  example_count: number;
  jsonl_sha256: string;
  preview_lines: string[];
  pareto_curve: ParetoPoint[];
}> {
  return jsonFetch("/api/v1/sft/export", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ pack_id: packId }),
  });
}

export async function launchSFTTuning(jobId: string, baseModel: string): Promise<{
  job: SFTJobRecord;
  live_tuning_submitted: boolean;
  pareto_curve: ParetoPoint[];
}> {
  return jsonFetch("/api/v1/sft/launch", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ job_id: jobId, base_model: baseModel, execute_live_tuning: false }),
  });
}

export async function editHITLDecision(
  decisionId: string,
  payload: {
    reviewer_disposition: string;
    corrected_fields: Record<string, unknown>;
    reviewer_notes: string;
    add_to_sft_golden: boolean;
  }
): Promise<HITLDecisionRecord> {
  const res = await jsonFetch<{ decision: HITLDecisionRecord }>(`/api/v1/hitl/${decisionId}/edit`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return res.decision;
}

export async function approveHITLDecision(
  decisionId: string,
  approvedBy: string,
  payloadSha256: string
): Promise<HITLDecisionRecord> {
  const res = await jsonFetch<{ decision: HITLDecisionRecord }>(`/api/v1/hitl/${decisionId}/approve`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ approved_by: approvedBy, payload_sha256: payloadSha256 }),
  });
  return res.decision;
}

export async function finalizeHITLDecision(
  decisionId: string,
  payloadSha256: string,
  approvalToken: string,
  webhookUrl = ""
): Promise<{ decision: HITLDecisionRecord; golden_correction: GoldenCorrectionRecord | null }> {
  return jsonFetch(`/api/v1/hitl/${decisionId}/finalize`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      payload_sha256: payloadSha256,
      approval_token: approvalToken,
      webhook_url: webhookUrl,
    }),
  });
}

export async function estimateTCO(params: {
  monthly_packets: number;
  synthesis_model: string;
  manual_case_cost_usd: number;
  avg_pages_per_packet: number;
  straight_through_rate: number;
  exception_time_savings_rate: number;
  use_docai_layout: boolean;
  enable_tier2_fhir_iap: boolean;
}): Promise<TCOEstimate> {
  return jsonFetch<TCOEstimate>("/api/v1/tco/estimate", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  });
}

export async function uploadBYOPolicy(packId: string, topic: string, file: File): Promise<Record<string, unknown>> {
  const fd = new FormData();
  fd.append("pack_id", packId);
  fd.append("topic", topic);
  fd.append("file", file);
  return jsonFetch("/api/v1/ingest/policy", { method: "POST", body: fd });
}

export async function uploadBYOPacket(
  packId: string,
  amountUsd: number,
  claimant: string,
  file: File
): Promise<Record<string, unknown>> {
  const fd = new FormData();
  fd.append("pack_id", packId);
  fd.append("amount_usd", String(amountUsd));
  fd.append("claimant_or_entity", claimant);
  fd.append("file", file);
  return jsonFetch("/api/v1/ingest/packet", { method: "POST", body: fd });
}

export async function fetchIngestedItems(packId?: string): Promise<{
  policies: Array<Record<string, unknown>>;
  packets: Array<Record<string, unknown>>;
}> {
  const q = packId ? `?pack_id=${encodeURIComponent(packId)}` : "";
  return jsonFetch(`/api/v1/ingest/items${q}`);
}

export async function deleteIngestedItem(itemId: string): Promise<void> {
  await jsonFetch(`/api/v1/ingest/${encodeURIComponent(itemId)}`, { method: "DELETE" });
}

async function consumeSSE<T>(
  url: string,
  body: Record<string, unknown>,
  onStage: (ev: StageEvent) => void,
  signal?: AbortSignal
): Promise<T> {
  const resp = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal,
  });
  if (!resp.ok || !resp.body) {
    let detail = `HTTP ${resp.status}`;
    try {
      const err = (await resp.json()) as { detail?: string };
      if (err.detail) detail = err.detail;
    } catch {
      /* ignore */
    }
    throw new Error(detail);
  }
  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let currentEvent = "message";
  let finalData: T | null = null;

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const lines = buffer.split("\n");
    buffer = lines.pop() ?? "";
    for (const rawLine of lines) {
      const line = rawLine.trim();
      if (!line) continue;
      if (line.startsWith("event:")) {
        currentEvent = line.slice(6).trim();
      } else if (line.startsWith("data:")) {
        const parsed = JSON.parse(line.slice(5).trim()) as unknown;
        if (currentEvent === "stage") {
          onStage(parsed as StageEvent);
        } else if (currentEvent === "complete") {
          finalData = parsed as T;
        } else if (currentEvent === "error") {
          const errObj = parsed as { detail?: string };
          throw new Error(errObj.detail || "Streaming error");
        }
      }
    }
  }
  if (!finalData) {
    throw new Error("Stream ended without a final completion event.");
  }
  return finalData;
}

export async function streamAdjudicate(
  req: {
    pack_id: string;
    case_id: string;
    synthesis_model: string;
    mode: ExecutionMode;
    upload_id?: string;
  },
  onStage: (ev: StageEvent) => void,
  signal?: AbortSignal
): Promise<{ result: AdjudicationRunResult; hitl_decision: HITLDecisionRecord }> {
  return consumeSSE("/api/v1/adjudicate/stream", req, onStage, signal);
}

export async function streamCompare(
  req: {
    pack_id: string;
    case_id: string;
    synthesis_model: string;
    judge_model: string;
    mode: ExecutionMode;
  },
  onStage: (ev: StageEvent) => void,
  signal?: AbortSignal
): Promise<CompareCompletePayload> {
  return consumeSSE("/api/v1/compare/stream", req, onStage, signal);
}
