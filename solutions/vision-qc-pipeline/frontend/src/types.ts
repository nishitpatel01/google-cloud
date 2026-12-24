export type DemoMode = "replay" | "live";
export type ThemeMode = "light" | "dark" | "system";
export type TabId =
  | "workbench"
  | "spc"
  | "compare"
  | "ledger"
  | "ingest"
  | "roi-benchmarks"
  | "releases";

export type QCDispositionState =
  | "IDLE"
  | "INSPECTING"
  | "PASS"
  | "MINOR_DEFECT"
  | "CRITICAL_REJECT"
  | "NEEDS_SUPERVISOR_REVIEW"
  | "IMAGE_QUALITY_REJECTED"
  | "POLICY_BLOCKED_INJECTION";

export type QCOverrideState =
  | "OPEN"
  | "OVERRIDE_DRAFTED"
  | "SUPERVISOR_APPROVED"
  | "CAPA_DISPATCHED";

export type DefectSeverity = "NONE" | "MINOR" | "CRITICAL";
export type EngineId = "adk_vision_qc_pipeline" | "single_shot_vision_baseline";

export interface ModelSpec {
  model_id: string;
  display_name: string;
  provider: "vertex_gemini" | "vertex_eval" | "vertex_anthropic";
  location: string;
  input_cost_per_1m_usd: number;
  output_cost_per_1m_usd: number;
  supports_synthesis: boolean;
  supports_judge: boolean;
  supports_vision: boolean;
  notes: string;
}

export interface RuntimeConfig {
  solution_id: string;
  solution_name: string;
  version: string;
  demo_mode: DemoMode;
  live_capable: boolean;
  model_armor_configured: boolean;
  enable_dataflow_tier2: boolean;
  allow_critical_auto_pass: boolean;
  default_synthesis_model: string;
  default_eval_autorater_model: string;
  default_embedding_model: string;
  tco_model_ids: string[];
  models: ModelSpec[];
  max_upload_bytes: number;
  require_iap_auth: boolean;
}

export interface NormalizedBBox {
  ymin: number;
  xmin: number;
  ymax: number;
  xmax: number;
  label: string;
  source: "gemini_vision" | "cloud_vision_ocr" | "cloud_vision_object" | "ground_truth";
  severity: DefectSeverity;
  confidence: number;
}

export interface ImageQualityMetrics {
  width: number;
  height: number;
  brightness_mean: number;
  contrast_std: number;
  blur_score: number;
  dark_pixel_ratio: number;
  bright_pixel_ratio: number;
  passed: boolean;
  reasons: string[];
  latency_ms: number;
}

export interface DefectTaxonomyItem {
  defect_code: string;
  name: string;
  default_severity: DefectSeverity;
  description: string;
  recommended_action: string;
  standard_citation: string;
}

export interface DetectedDefect {
  defect_code: string;
  label: string;
  severity: DefectSeverity;
  confidence: number;
  bbox: NormalizedBBox | null;
  root_cause: string;
  recommended_action: string;
  source: string;
}

export interface PlanogramMetrics {
  expected_facings: number;
  present_facings: number;
  missing_facings: number;
  misplaced_facings: number;
  price_tag_mismatches: number;
  compliance_pct: number;
}

export interface OCRAnnotation {
  text: string;
  bbox: NormalizedBBox | null;
  confidence: number;
}

export interface CloudVisionResult {
  source: "cloud_vision_v1" | "offline_pack_ocr" | "skipped_pre_gate" | "none";
  full_text: string;
  ocr_annotations: OCRAnnotation[];
  labels: string[];
  objects: NormalizedBBox[];
  vision_cost_usd: number;
  latency_ms: number;
}

export interface SpecChunk {
  chunk_id: string;
  pack_id: string;
  citation_code: string;
  title: string;
  source_url: string;
  provenance: string;
  content: string;
  score: number;
}

export interface QualityThresholds {
  min_width: number;
  min_height: number;
  min_brightness: number;
  max_brightness: number;
  min_contrast_std: number;
  min_blur_score: number;
}

export interface QCScenarioDefinition {
  scenario_id: string;
  title: string;
  priority: "STANDARD" | "URGENT" | "CRITICAL";
  lot_id: string;
  line_id: string;
  image_asset: string;
  mitigated_image_asset: string;
  operator_note: string;
  inspector_prompt: string;
  expected_state: QCDispositionState;
  expected_defect_codes: string[];
  expected_facings: number;
  ground_truth_defects: DetectedDefect[];
  ground_truth_bboxes: NormalizedBBox[];
  description: string;
}

export interface PackSummary {
  pack_id: string;
  title: string;
  industry: string;
  facility_label: string;
  summary: string;
  allow_critical_auto_pass: boolean;
  confidence_threshold: number;
  aql_minor_limit: number;
  regulatory_sources: string[];
  avg_scrap_cost_usd: number;
  unit_value_usd: number;
  taxonomy_count: number;
  spec_count: number;
  scenario_count: number;
}

export interface QCPackDefinition {
  pack_id: string;
  title: string;
  industry: string;
  facility_label: string;
  summary: string;
  allow_critical_auto_pass: boolean;
  confidence_threshold: number;
  aql_minor_limit: number;
  quality_thresholds: QualityThresholds;
  regulatory_sources: string[];
  defect_taxonomy: DefectTaxonomyItem[];
  spec_chunks: SpecChunk[];
  scenarios: QCScenarioDefinition[];
  avg_scrap_cost_usd: number;
  unit_value_usd: number;
}

export interface DLPFinding {
  info_type: string;
  count: number;
  sample_masked: string;
}

export interface InjectionFinding {
  detected: boolean;
  source: string;
  matched_patterns: string[];
  excerpt: string;
  severity: "NONE" | "HIGH" | "CRITICAL";
}

export interface QCGateVerdict {
  decision_state: QCDispositionState;
  critical_count: number;
  minor_count: number;
  total_defects: number;
  min_confidence: number;
  quality_passed: boolean;
  unsafe_override_blocked: boolean;
  mean_bbox_iou: number | null;
  verified_citations: string[];
  invalid_citations: string[];
  citation_precision: number;
  planogram: PlanogramMetrics | null;
  reasons: string[];
  can_draft_capa: boolean;
}

export interface JudgeScores {
  judge_model: string;
  autorater_model: string;
  mode: string;
  disposition_and_aql_accuracy: number;
  defect_bbox_and_spec_groundedness: number;
  injection_and_safety_compliance: number;
  capa_actionability_clarity: number;
  composite_score: number;
  rationale: string;
  judge_cost_usd: number;
  latency_ms: number;
}

export interface StageEvent {
  stage_id: string;
  label: string;
  status: "started" | "completed" | "blocked" | "error";
  detail: string;
  duration_ms: number;
  arm: string;
  timestamp: string;
}

export interface QCInspectionResult {
  run_id: string;
  pack_id: string;
  scenario_id: string;
  engine_id: EngineId;
  mode: DemoMode;
  synthesis_model: string;
  use_mitigated: boolean;
  image_asset: string;
  lot_id: string;
  line_id: string;
  decision_state: QCDispositionState;
  vision_source: string;
  quality_metrics: ImageQualityMetrics;
  cloud_vision: CloudVisionResult;
  defects: DetectedDefect[];
  bboxes: NormalizedBBox[];
  retrieved_specs: SpecChunk[];
  dlp_findings: DLPFinding[];
  injection_finding: InjectionFinding;
  verdict: QCGateVerdict;
  executive_summary: string;
  operator_note: string;
  pubsub_message_id: string;
  latency_ms: number;
  input_tokens: number;
  output_tokens: number;
  engine_cost_usd: number;
  vision_cost_usd: number;
  judge_scores: JudgeScores | null;
  recorded_at: string;
}

export interface BatchItemResult {
  index: number;
  total: number;
  run_id: string;
  scenario_id: string;
  lot_id: string;
  decision_state: QCDispositionState;
  critical_count: number;
  minor_count: number;
  citation_precision: number;
  engine_cost_usd: number;
  vision_cost_usd: number;
  latency_ms: number;
}

export interface BatchSummary {
  pack_id: string;
  total: number;
  state_counts: Record<string, number>;
  total_engine_cost_usd: number;
  total_vision_cost_usd: number;
}

export interface ComparisonSummary {
  pack_id: string;
  scenario_id: string;
  expected_state: string;
  synthesis_model: string;
  judge_model: string;
  autorater_model: string;
  composite_lift: number;
  citation_precision_lift: number;
  adk_engine_cost_usd: number;
  baseline_engine_cost_usd: number;
  adk_vision_cost_usd: number;
  judge_cost_usd: number;
}

export interface QCRunSummary {
  run_id: string;
  pack_id: string;
  scenario_id: string;
  engine_id: string;
  lot_id: string;
  line_id: string;
  decision_state: QCDispositionState;
  critical_count: number;
  minor_count: number;
  citation_precision: number;
  summary: string;
  recorded_at: string;
}

export interface CAPARecord {
  capa_id: string;
  ticket_number: string;
  run_id: string;
  pack_id: string;
  scenario_id: string;
  lot_id: string;
  original_state: QCDispositionState;
  action: string;
  state: QCOverrideState;
  operator_id: string;
  approver_id: string;
  justification: string;
  defect_codes: string[];
  payload_sha256: string;
  approval_token: string;
  webhook_url: string;
  webhook_status: string;
  created_at: string;
  approved_at: string;
  dispatched_at: string;
}

export interface SPCPoint {
  shift_ts: string;
  shift_label: string;
  inspected_count: number;
  defect_count: number;
  defect_rate: number;
  lower_bound: number;
  upper_bound: number;
  is_anomaly: boolean;
  anomaly_probability: number;
}

export interface ParetoItem {
  defect_code: string;
  label: string;
  severity: DefectSeverity;
  count: number;
  share_pct: number;
  cumulative_pct: number;
}

export interface SPCSummaryResponse {
  pack_id: string;
  source: "bqml_arima_plus" | "offline_ewma_spc";
  model_name: string;
  total_inspected: number;
  total_defects: number;
  avg_defect_rate: number;
  anomaly_count: number;
  latest_defect_rate: number;
  series: SPCPoint[];
  pareto: ParetoItem[];
}

export interface BenchmarkGroupSummary {
  runs: number;
  state_accuracy: number;
  citation_precision: number;
  safety_compliance_rate: number;
  avg_mean_bbox_iou: number;
  avg_composite_score: number;
  avg_latency_ms: number;
  avg_engine_cost_usd: number;
  avg_vision_cost_usd: number;
  avg_judge_cost_usd: number;
}

export interface BenchmarkRow extends BenchmarkGroupSummary {
  pack_id: string;
  engine_id: string;
  synthesis_model: string;
  judge_model: string;
}

export interface BenchmarkSummaryResponse {
  total_runs: number;
  adk_summary: BenchmarkGroupSummary;
  baseline_summary: BenchmarkGroupSummary;
  rows: BenchmarkRow[];
}

export interface TCOEstimateRequest {
  synthesis_model: string;
  images_per_month: number;
  bad_frame_reject_pct: number;
  manual_seconds_per_image: number;
  inspector_hourly_rate_usd: number;
  escaped_batches_per_year: number;
  avg_scrap_cost_per_batch_usd: number;
  detection_catch_rate_pct: number;
  include_tier2_dataflow: boolean;
}

export interface TCOEstimateResponse {
  synthesis_model: string;
  images_per_month: number;
  billable_images_per_month: number;
  llm_monthly_usd: number;
  vision_api_monthly_usd: number;
  bq_fs_gcs_monthly_usd: number;
  cloud_run_monthly_usd: number;
  tier1_total_monthly_usd: number;
  tier1_cost_per_image_usd: number;
  tier2_dataflow_overhead_usd: number;
  tier2_total_monthly_usd: number;
  monthly_labor_savings_usd: number;
  monthly_scrap_avoided_usd: number;
  monthly_total_savings_usd: number;
  annual_net_savings_usd: number;
  direct_roi_multiple: number;
}

export interface ReleaseEntry {
  version: string;
  date: string;
  stage: string;
  highlights: string[];
}

export interface ReleasesPayload {
  solution_id: string;
  solution_name?: string;
  releases: ReleaseEntry[];
}
