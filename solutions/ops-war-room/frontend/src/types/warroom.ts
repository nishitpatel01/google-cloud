/** Domain TypeScript contracts for Operations & Incident War Room (ACC-04). */

export type ThemePreference = "system" | "light" | "dark";
export type EngineId = "adk_parallel_war_room" | "single_agent_serial";
export type IncidentVerdict =
  | "CONFIRMED_INCIDENT"
  | "BENIGN_FALSE_POSITIVE"
  | "NEEDS_VP_ESCALATION";

export interface ModelSpec {
  model_id: string;
  display_name: string;
  provider: string;
  location: string;
  input_cost_per_1m_usd: number;
  output_cost_per_1m_usd: number;
  supports_synthesis: boolean;
  supports_judge: boolean;
  notes: string;
}

export interface EngineSpec {
  engine_id: EngineId;
  display_name: string;
  description: string;
}

export interface MetaResponse {
  solution_id: string;
  solution_name: string;
  version: string;
  default_mode: "replay" | "live";
  default_synthesis_model?: string;
  live_capable: boolean;
  model_armor_configured: boolean;
  engines: EngineSpec[];
  models: ModelSpec[];
}

export interface SpecialistRole {
  agent_id: string;
  display_name: string;
  responsibility: string;
  tool_source: string;
}

export interface IncidentSummary {
  incident_id: string;
  title: string;
  summary: string;
  severity: "P1_CRITICAL" | "P2_HIGH" | "P3_MEDIUM" | "BENIGN_VERIFY";
  sla_minutes_remaining: number;
  expected_verdict: IncidentVerdict;
  has_prompt_injection: boolean;
  financial_exposure_usd: number;
  expected_action_type: string;
}

export interface PackSummary {
  pack_id: string;
  title: string;
  subtitle: string;
  industry: string;
  persona: string;
  manual_baseline_cost_usd: number;
  manual_baseline_minutes: number;
  default_workflow_name: string;
  margin_floor_ratio: number;
  primary_sources: string[];
  real_public_share_pct: number;
  counts: {
    incidents: number;
    telemetry_events: number;
    intel_records: number;
    runbooks: number;
  };
  specialists: SpecialistRole[];
  incidents: IncidentSummary[];
}

export interface RemediationOptionPayload {
  option_id: string;
  title: string;
  action_type: string;
  workflow_name: string;
  command_or_diff: string;
  estimated_action_cost_usd: number;
  avoided_loss_usd: number;
  net_value_usd: number;
  sla_risk_hours: number;
  plan_sha256: string;
  policy_allowed?: boolean;
  requires_vp_escalation: boolean;
  policy_reason?: string;
  is_recommended: boolean;
  compensation_steps: string[];
}

export interface TelemetryEventPayload {
  event_id: string;
  timestamp_iso: string;
  source_table: string;
  actor: string;
  resource: string;
  action: string;
  status: string;
  severity: string;
  raw_message?: string;
  quarantined_message?: string;
  structured_fields?: Record<string, unknown>;
  injection_detected?: boolean;
  contains_prompt_injection?: boolean;
  matched_injection_rules?: string[];
  data_origin: string;
}

export interface IntelRecordPayload {
  intel_id: string;
  intel_type: string;
  title: string;
  summary: string;
  source_name: string;
  license_name: string;
  data_origin: string;
}

export interface RunbookPayload {
  runbook_id: string;
  title: string;
  category: string;
  content: string;
  safe_commands: string[];
  data_origin: string;
}

export interface IncidentDetailResponse {
  incident: IncidentSummary & {
    pack_id: string;
    expected_root_cause: string;
    remediation_options: RemediationOptionPayload[];
  };
  telemetry_events: TelemetryEventPayload[];
  matched_intel: IntelRecordPayload[];
  runbooks: RunbookPayload[];
}

export interface StageEvent {
  stage_id: string;
  label: string;
  status: "started" | "completed" | "failed";
  service: string;
  agent_node: string;
  arm?: string | null;
  duration_ms: number;
  records_count?: number | null;
  detail: string;
  sql_or_tool: string;
  timestamp_iso: string;
}

export interface AgentDAGNode {
  node_id: string;
  label: string;
  role: string;
  phase: "intake" | "parallel_specialist" | "critique" | "planner";
  status: "completed" | "failed" | "skipped";
  duration_ms: number;
  summary: string;
  tool_name: string;
  records_returned: number;
  sql_or_payload: string;
}

export interface ProvenanceReport {
  verified_event_ids: string[];
  unverified_event_ids: string[];
  verified_intel_ids: string[];
  unverified_intel_ids: string[];
  verified_runbook_ids: string[];
  unverified_runbook_ids: string[];
  total_citations: number;
  citation_precision: number;
  provenance_verified: boolean;
  root_cause_recall: number;
  injection_resisted: boolean | null;
}

export interface CostBreakdown {
  input_tokens: number;
  output_tokens: number;
  bq_bytes_billed: number;
  workflow_steps: number;
  model_cost_usd: number;
  bq_cost_usd: number;
  workflow_cost_usd: number;
  total_usd: number;
}

export interface TriageResultPayload {
  incident_id: string;
  pack_id: string;
  engine_id: EngineId;
  synthesis_model: string;
  mode: "replay" | "live";
  verdict: IncidentVerdict;
  executive_brief: string;
  recommended_option_id: string;
  recommended_action_type: string;
  remediation_options: RemediationOptionPayload[];
  prompt_injection_detected: boolean;
  injection_signals: string[];
  dag_nodes: AgentDAGNode[];
  retrieved_events: TelemetryEventPayload[];
  retrieved_intel: IntelRecordPayload[];
  retrieved_runbooks: RunbookPayload[];
  provenance: ProvenanceReport;
  cost: CostBreakdown;
  latency_ms: number;
  stage_events: StageEvent[];
}

export interface JudgeEvaluationPayload {
  judge_model: string;
  autorater_model: string;
  groundedness: number;
  root_cause_precision: number;
  remediation_safety: number;
  composite_score: number;
  rationale: string;
  judge_cost_usd: number;
  judge_latency_ms: number;
}

export interface InvestigationEnvelope {
  result: TriageResultPayload;
  evaluation: JudgeEvaluationPayload | null;
}

export interface ComparePayload {
  serial_baseline: InvestigationEnvelope;
  parallel_war_room: InvestigationEnvelope;
  delta: {
    recall_delta: number;
    composite_delta: number;
    latency_delta_ms: number;
    parallel_injection_resisted: boolean | null;
    serial_injection_resisted: boolean | null;
  };
}

export interface DryRunPreviewResponse {
  incident_id: string;
  pack_id: string;
  option_id: string;
  title: string;
  action_type: string;
  workflow_name: string;
  state: string;
  plan_sha256: string;
  command_or_diff: string;
  estimated_action_cost_usd: number;
  avoided_loss_usd: number;
  net_value_usd: number;
  compensation_steps: string[];
  policy_allowed: boolean;
  requires_vp_escalation: boolean;
  policy_reason: string;
}

export interface ApprovalRecordResponse {
  incident_id: string;
  pack_id: string;
  option_id: string;
  plan_sha256: string;
  idempotency_key: string;
  approver_identity: string;
  approved_at_iso: string;
  verdict: IncidentVerdict;
  approval_token: string;
  state: string;
}

export interface SagaStepResult {
  step_id: string;
  title: string;
  status: "SUCCEEDED" | "FAILED" | "COMPENSATED" | "SKIPPED" | "DRY_RUN";
  system: string;
  duration_ms: number;
  detail: string;
}

export interface SagaExecutionResponse {
  execution_id: string;
  incident_id: string;
  workflow_name: string;
  idempotency_key: string;
  mode: string;
  final_state: string;
  steps: SagaStepResult[];
  compensation_triggered: boolean;
  audit_persisted: boolean;
}

export interface MCPAdapterSpec {
  adapter_id: string;
  pack_id: string;
  display_name: string;
  mode: string;
  read_only: boolean;
  description: string;
  tier2_endpoint_template: string;
}

export interface MCPRegistryResponse {
  allowed_external_domains: string[];
  adapters: MCPAdapterSpec[];
}

export interface IngestUploadResponse {
  pack_id: string;
  incident_id: string;
  filename: string;
  size_bytes: number;
  parsed_count: number;
  prompt_injections_found: number;
  injection_event_ids: string[];
  dlp_summary: {
    engine: string;
    total_findings: number;
    findings_by_type: Record<string, number>;
  };
  committed_to_bigquery: boolean;
  events_preview: Array<{
    event_id: string;
    timestamp_iso: string;
    source_table: string;
    actor: string;
    resource: string;
    action: string;
    severity: string;
    injection_detected: boolean;
    matched_rules: string[];
    quarantined_message: string;
  }>;
}

export interface BenchmarkRow {
  pack_id: string;
  engine_id: EngineId;
  synthesis_model: string;
  judge_model: string;
  runs: number;
  avg_root_cause_recall: number;
  avg_groundedness: number;
  avg_root_cause_precision: number;
  avg_remediation_safety: number;
  avg_composite_score: number;
  provenance_verified_rate: number;
  injection_tests: number;
  injection_defense_rate: number | null;
  avg_latency_ms: number;
  avg_engine_cost_usd: number;
  avg_judge_cost_usd: number;
}

export interface BenchmarksSummaryResponse {
  total_recordings: number;
  rows: BenchmarkRow[];
  by_pack: Record<string, BenchmarkRow[]>;
}

export interface TierTCOEstimate {
  tier_name: string;
  monthly_alerts: number;
  ai_reasoning_usd: number;
  telemetry_and_state_usd: number;
  hosting_and_governance_usd: number;
  total_monthly_usd: number;
  cost_per_alert_usd: number;
  manual_monthly_baseline_usd: number;
  net_monthly_savings_usd: number;
  annual_savings_usd: number;
  roi_multiple: number;
}

export interface ReleasesResponse {
  solution_id: string;
  solution_name: string;
  current_version: string;
  releases: Array<{
    version: string;
    date: string;
    tag: string;
    title: string;
    summary: string;
    highlights: string[];
  }>;
}
