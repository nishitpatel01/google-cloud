export type ThemePreference = "system" | "light" | "dark";
export type ExecutionMode = "replay" | "live";

export interface ModelSpec {
  model_id: string;
  display_name: string;
  provider: "vertex_gemini" | "vertex_eval" | "vertex_anthropic";
  location: string;
  input_cost_per_1m_usd: number;
  output_cost_per_1m_usd: number;
  supports_synthesis: boolean;
  supports_judge: boolean;
  notes: string;
}

export interface EngineSpec {
  engine_id: "adk_self_correcting_loop" | "single_shot_sql_baseline";
  display_name: string;
  description: string;
}

export interface MetaResponse {
  solution_id: string;
  solution_name: string;
  version: string;
  default_mode: ExecutionMode;
  default_synthesis_model: string;
  live_capable: boolean;
  model_armor_configured: boolean;
  max_bytes_billed: number;
  bq_dataset: string;
  engines: EngineSpec[];
  models: ModelSpec[];
}

export interface SampleQuestion {
  question_id: string;
  title: string;
  question: string;
  category: string;
  expected_sql_features: string[];
  expected_chart_type: "bar" | "line_forecast" | "waterfall" | "table";
  fanout_trap: boolean;
  manual_minutes_saved: number;
  reference_notes: string;
}

export interface PackSummary {
  pack_id: string;
  title: string;
  industry: string;
  persona: string;
  tagline: string;
  manual_baseline_cost_usd: number;
  manual_baseline_hours: number;
  public_data_badge: string;
  real_public_share_pct: number;
  uses_biglake_parquet: boolean;
  supports_mlops_ct: boolean;
  primary_tables: string[];
  metrics_glossary: Record<string, unknown>;
  record_counts: Record<string, number>;
  questions: SampleQuestion[];
}

export interface TableSchema {
  table_name: string;
  table_type: string;
  dataset_id: string;
  is_biglake_parquet: boolean;
  row_count_hint: number | null;
  columns: { name: string; data_type: string; is_nullable: boolean }[];
}

export interface SchemaResponse {
  dataset_id: string;
  source: string;
  tables: TableSchema[];
  metrics_glossary: Record<string, unknown>;
}

export interface LoopStageEvent {
  stage_id: string;
  label: string;
  status: "started" | "completed" | "warning" | "failed";
  service: string;
  agent_node: string;
  iteration: number | null;
  arm: string | null;
  duration_ms: number;
  row_count: number | null;
  bytes_processed: number | null;
  cache_hit: boolean | null;
  detail: string;
  sql_preview: string;
  timestamp_iso: string;
}

export interface SQLTelemetry {
  sql: string;
  dry_run_bytes_processed: number;
  bytes_billed: number;
  cache_hit: boolean;
  execution_ms: number;
  row_count: number;
  uses_biglake_parquet: boolean;
  bq_scan_cost_usd: number;
  job_id: string;
}

export interface CritiqueVerdict {
  passed: boolean;
  empty_slice: boolean;
  join_fanout_detected: boolean;
  fanout_ratio: number | null;
  numeric_groundedness: number;
  unverified_numbers: string[];
  diagnostics: string[];
}

export interface LoopIterationRecord {
  iteration: number;
  status: string;
  sql: string;
  dry_run_bytes: number;
  cache_hit: boolean;
  row_count: number;
  critic_passed: boolean;
  diagnostic_feedback: string;
  latency_ms: number;
}

export interface ChartSpec {
  chart_type: "bar" | "line_forecast" | "waterfall" | "table";
  title: string;
  x_key: string;
  y_keys: string[];
  y_unit: string;
  lower_bound_key: string | null;
  upper_bound_key: string | null;
  series_type_key: string | null;
}

export interface JudgeScores {
  judge_model: string;
  sql_correctness: number;
  numeric_groundedness: number;
  executive_clarity: number;
  composite_score: number;
  rationale: string;
  judge_cost_usd: number;
  judge_latency_ms: number;
}

export interface AnalysisResult {
  run_id: string;
  pack_id: string;
  question_id: string;
  question: string;
  engine_id: "adk_self_correcting_loop" | "single_shot_sql_baseline";
  synthesis_model: string;
  mode: ExecutionMode;
  final_status: string;
  iterations: LoopIterationRecord[];
  final_sql: string;
  sql_telemetry: SQLTelemetry | null;
  rows: Record<string, unknown>[];
  chart_spec: ChartSpec | null;
  narrative: string;
  key_findings: string[];
  critique: CritiqueVerdict | null;
  total_latency_ms: number;
  input_tokens: number;
  output_tokens: number;
  engine_cost_usd: number;
  judge_scores: JudgeScores | null;
  recorded_at: string;
}

export interface ShapleyFeatureAttribution {
  feature: string;
  feature_value: string;
  attribution: number;
  direction: "increases_risk" | "reduces_risk";
}

export interface AccountRiskPrediction {
  customer_id: string;
  contract_type: string;
  tenure_months: number;
  monthly_charges_usd: number;
  total_charges_usd: number;
  internet_service: string;
  tech_support: string;
  churn_probability: number;
  risk_tier: "HIGH" | "MEDIUM" | "LOW";
  annual_arr_at_risk_usd: number;
  baseline_prediction: number;
  top_attributions: ShapleyFeatureAttribution[];
  recommended_action: string;
}

export interface MLOpsAccountsResponse {
  source: string;
  model_name: string;
  excluded_protected_features: string[];
  count: number;
  total_arr_at_risk_usd: number;
  accounts: AccountRiskPrediction[];
}

export interface CSMDraftResponse {
  customer_id: string;
  synthesis_model: string;
  mode: ExecutionMode;
  subject: string;
  email_body: string;
  cited_shapley_drivers: string[];
  offer_summary: string;
  cost_usd: number;
}

export interface DriftFeatureScore {
  feature: string;
  psi: number;
  js_divergence: number;
  status: "HEALTHY" | "DRIFT_WARNING" | "DRIFT_BREACHED";
  baseline_bins: number[];
  live_bins: number[];
  bin_labels: string[];
}

export interface DriftReport {
  pack_id: string;
  model_name: string;
  drift_severity_injected: number;
  max_psi: number;
  avg_js_divergence: number;
  overall_status: "HEALTHY" | "DRIFT_WARNING" | "DRIFT_BREACHED";
  ct_trigger_recommended: boolean;
  features: DriftFeatureScore[];
}

export interface FairnessGroupMetric {
  attribute: string;
  group: string;
  sample_count: number;
  positive_rate: number;
  false_positive_rate: number;
  true_positive_rate: number;
}

export interface FairnessAudit {
  excluded_training_features: string[];
  max_fpr_gap: number;
  max_tpr_gap: number;
  passed: boolean;
  groups: FairnessGroupMetric[];
}

export interface CTGateEvaluation {
  champion_model: string;
  challenger_model: string;
  champion_roc_auc: number;
  challenger_roc_auc: number;
  auc_delta: number;
  champion_log_loss: number;
  challenger_log_loss: number;
  fairness_audit: FairnessAudit;
  gate_passed: boolean;
  reasons: string[];
  challenger_sha256: string;
}

export interface CTRunRecord {
  ct_run_id: string;
  pack_id: string;
  state: string;
  drift_psi: number;
  gate_evaluation: CTGateEvaluation | null;
  challenger_sha256: string;
  approval_token: string;
  approved_by: string;
  vertex_model_resource: string;
  workflow_execution_id: string;
  created_at: string;
  updated_at: string;
}

export interface IngestUploadResponse {
  filename: string;
  format: string;
  size_bytes: number;
  total_rows: number;
  columns: { name: string; type: string }[];
  preview_rows: Record<string, unknown>[];
  dlp_engine: string;
  pii_findings_total: number;
  pii_findings_by_type: Record<string, number>;
  target_table: string;
  loaded_to_bigquery: boolean;
}

export interface MetricsValidationResponse {
  valid: boolean;
  metric_count: number;
  metrics: { metric: string; formula: string; unit: string; notes: string }[];
  join_rules: string[];
}

export interface BenchmarkSummaryRow {
  pack_id: string;
  engine_id: string;
  synthesis_model: string;
  judge_model: string;
  runs: number;
  sql_valid_rate: number;
  anti_fanout_pass_rate: number;
  avg_numeric_groundedness: number;
  avg_composite_score: number;
  avg_iterations: number;
  avg_latency_ms: number;
  avg_bytes_processed: number;
  avg_engine_cost_usd: number;
  avg_judge_cost_usd: number;
}

export interface BenchmarksSummaryResponse {
  total_recordings: number;
  rows: BenchmarkSummaryRow[];
}

export interface TierTCOEstimate {
  tier_name: string;
  ai_reasoning_usd: number;
  lakehouse_bq_ml_usd: number;
  hosting_and_ct_governance_usd: number;
  total_monthly_usd: number;
  cost_per_query_usd: number;
  manual_monthly_baseline_usd: number;
  annual_savings_usd: number;
  roi_multiple: number;
}

export interface ReleasesResponse {
  solution_id: string;
  solution_name?: string;
  releases: {
    version: string;
    date: string;
    stage: string;
    highlights: string[];
  }[];
}
