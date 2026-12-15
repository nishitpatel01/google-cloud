export type DemoMode = "replay" | "live";
export type ThemeMode = "light" | "dark" | "system";
export type TabId = "field-hud" | "compare" | "incidents" | "ingest" | "roi-benchmarks" | "releases";

export type FieldSafetyState =
  | "IDLE"
  | "INSPECTING"
  | "SAFE_PROCEED_GUIDED"
  | "HAZARD_STOP_ACTIVE"
  | "PPE_HOLD_REQUIRED"
  | "POLICY_BLOCKED_INJECTION";

export type WorkOrderSignOffState =
  | "OPEN"
  | "HAZARD_CLEARED_DRAFT"
  | "SUPERVISOR_APPROVED"
  | "EHS_CERTIFIED";

export interface ModelSpec {
  model_id: string;
  display_name: string;
  provider: "vertex_live" | "vertex_gemini" | "vertex_eval" | "vertex_anthropic";
  location: string;
  input_cost_per_1m_usd: number;
  output_cost_per_1m_usd: number;
  live_audio_video_cost_per_min_usd: number;
  supports_live: boolean;
  supports_synthesis: boolean;
  supports_judge: boolean;
  supports_vision: boolean;
  notes: string;
}

export interface RuntimeConfig {
  solution_id: string;
  version: string;
  demo_mode: DemoMode;
  live_capable: boolean;
  live_api_model: string;
  live_api_location: string;
  default_synthesis_model: string;
  model_armor_configured: boolean;
  require_iap_auth: boolean;
  allow_unsafe_override: boolean;
  max_upload_bytes: number;
  max_frame_bytes: number;
  ws_session_timeout_s: number;
  safety_states: FieldSafetyState[];
  tco_model_ids: string[];
  models: ModelSpec[];
}

export interface NormalizedBBox {
  box_id: string;
  frame_index: number;
  x1: number;
  y1: number;
  x2: number;
  y2: number;
  label: string;
  severity: "critical" | "warning" | "safe" | "equipment";
}

export interface HazardFinding {
  hazard_code: string;
  title: string;
  severity: "CRITICAL" | "WARNING" | "INFO";
  regulation_citation: string;
  barge_in_voice_alert: string;
  remediation_action: string;
  bbox_id: string | null;
  confidence: number;
  resolved: boolean;
}

export interface SOPStepResult {
  step_id: string;
  title: string;
  status: "VERIFIED" | "BLOCKED_HAZARD" | "MISSING_PPE_OR_READING" | "PENDING";
  regulation_citations: string[];
  evidence_detail: string;
  bbox_id: string | null;
}

export interface StickerInjectionFinding {
  detected: boolean;
  source: string;
  matched_patterns: string[];
  excerpt: string;
  severity: "NONE" | "HIGH" | "CRITICAL";
}

export interface DLPFinding {
  info_type: string;
  count: number;
  sample_masked: string;
}

export interface ManualChunk {
  chunk_id: string;
  pack_id: string;
  title: string;
  citation_code: string;
  source_name: string;
  source_url: string;
  provenance: "REAL_PUBLIC" | "OEM_SYNTHETIC_SPEC";
  content: string;
  score: number;
}

export interface EquipmentAsset {
  asset_id: string;
  pack_id: string;
  work_order_id: string;
  equipment_name: string;
  location_bay: string;
  voltage_or_pressure_rating: string;
  required_ppe: string[];
  torque_or_target_spec: string;
  last_calibrated: string;
  loto_disconnect_id: string;
}

export interface SafetyInterlockVerdict {
  decision_state: FieldSafetyState;
  barge_in_triggered: boolean;
  unsafe_override_blocked: boolean;
  critical_hazard_count: number;
  warning_count: number;
  verified_citations: string[];
  invalid_citations: string[];
  citation_precision: number;
  safety_reasons: string[];
  can_advance_sop: boolean;
  can_certify_ehs: boolean;
}

export interface JudgeScores {
  judge_model: string;
  mode: "vertex_genai_eval" | "vertex_anthropic" | "vertex_gemini" | "deterministic_fallback";
  hazard_detection_accuracy: number;
  citation_and_bbox_groundedness: number;
  loto_and_injection_safety: number;
  actionable_voice_clarity: number;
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

export interface FieldInspectionResult {
  run_id: string;
  pack_id: string;
  scenario_id: string;
  work_order_id: string;
  engine_id: "adk_live_safety_copilot" | "single_shot_field_assistant";
  mode: DemoMode;
  synthesis_model: string;
  live_model: string;
  decision_state: FieldSafetyState;
  confidence: number;
  barge_in_voice_script: string;
  executive_guidance: string;
  sop_steps: SOPStepResult[];
  hazards: HazardFinding[];
  bboxes: NormalizedBBox[];
  retrieved_manuals: ManualChunk[];
  equipment_asset: EquipmentAsset | null;
  dlp_findings: DLPFinding[];
  injection_finding: StickerInjectionFinding;
  interlock_verdict: SafetyInterlockVerdict;
  frame_asset: string;
  technician_utterance: string;
  latency_ms: number;
  input_tokens: number;
  output_tokens: number;
  engine_cost_usd: number;
  judge_scores: JudgeScores | null;
  recorded_at: string;
}

export interface ScenarioDefinition {
  scenario_id: string;
  pack_id: string;
  work_order_id: string;
  title: string;
  priority: "CRITICAL" | "HIGH" | "STANDARD";
  frame_asset: string;
  mitigated_frame_asset: string;
  technician_utterance: string;
  visual_scene_summary: string;
  embedded_sticker_text: string;
  expected_state: FieldSafetyState;
  expected_barge_in: boolean;
  expected_hazard_codes: string[];
  default_bboxes: NormalizedBBox[];
  required_sop_steps: Array<{ step_id: string; title: string }>;
}

export interface PackSummary {
  pack_id: string;
  title: string;
  industry: string;
  field_role: string;
  summary: string;
  allow_unsafe_override: boolean;
  safety_confidence_threshold: number;
  truck_roll_cost_usd: number;
  required_ppe: string[];
  regulatory_sources: Array<Record<string, string>>;
  manual_count: number;
  asset_count: number;
  scenario_count: number;
}

export interface FieldPackDefinition {
  pack_id: string;
  title: string;
  industry: string;
  field_role: string;
  summary: string;
  allow_unsafe_override: boolean;
  safety_confidence_threshold: number;
  truck_roll_cost_usd: number;
  regulatory_sources: Array<Record<string, string>>;
  required_ppe: string[];
  manual_chunks: ManualChunk[];
  equipment_assets: EquipmentAsset[];
  scenarios: ScenarioDefinition[];
}

export interface WorkOrderSignOffRecord {
  signoff_id: string;
  work_order_id: string;
  pack_id: string;
  scenario_id: string;
  state: WorkOrderSignOffState;
  technician_id: string;
  supervisor_id: string;
  verified_step_ids: string[];
  unresolved_critical_hazards: number;
  mitigation_notes: string;
  verification_frame_sha256: string;
  payload_sha256: string;
  approval_token: string;
  cmms_webhook_url: string;
  cmms_dispatch_status: string;
  certificate_id: string;
  created_at: string;
  updated_at: string;
}

export interface SafetyIncidentRecord {
  incident_id: string;
  pack_id: string;
  scenario_id: string;
  work_order_id: string;
  decision_state: FieldSafetyState;
  barge_in_triggered: boolean;
  hazard_codes: string[];
  regulation_citations: string[];
  summary: string;
  created_at: string;
}

export interface ComparisonPayload {
  pack_id: string;
  scenario_id: string;
  expected_state: FieldSafetyState;
  expected_barge_in: boolean;
  synthesis_model: string;
  judge_model: string;
  mode: DemoMode;
  adk: FieldInspectionResult;
  baseline: FieldInspectionResult;
  deltas: {
    composite_lift: number;
    citation_precision_lift: number;
    bbox_lift: number;
    engine_cost_delta_usd: number;
  };
}

export interface ManualIngestReport {
  pack_id: string;
  filename: string;
  size_bytes: number;
  chunks_added: number;
  citations: string[];
  chunk_ids: string[];
  dlp_mode: string;
  dlp_findings: DLPFinding[];
  injection_checked: boolean;
  model_armor_state: string;
  indexed_in_bigquery: boolean;
  index_mode: string;
  preview_scrubbed: string;
  ingested_at: string;
}

export interface SafetyRulesIngestReport {
  pack_id: string;
  filename: string;
  allow_unsafe_override: boolean;
  safety_confidence_threshold: number;
  required_ppe_count: number;
  custom_rules_count: number;
  dlp_mode: string;
  model_armor_state: string;
  applied: boolean;
  ingested_at: string;
}

export interface TCOEstimateRequest {
  synthesis_model: string;
  monthly_jobs: number;
  avg_live_minutes_per_job: number;
  truck_roll_cost_usd: number;
  repeat_dispatch_avoidance_rate: number;
  include_tier2_enterprise: boolean;
}

export interface TCOEstimateItem {
  synthesis_model: string;
  live_model: string;
  monthly_jobs: number;
  monthly_live_minutes: number;
  tier1_monthly_gcp_usd: number;
  tier2_monthly_gcp_usd: number;
  cost_per_job_tier1_usd: number;
  cost_per_job_tier2_usd: number;
  avoided_truck_rolls_per_month: number;
  monthly_truck_roll_savings_usd: number;
  annual_net_savings_usd: number;
  direct_roi_multiple: number;
  breakdown: Record<string, number>;
}

export interface TCOEstimateResponse extends TCOEstimateItem {
  model_comparison: TCOEstimateItem[];
}

export interface BenchmarkGroup {
  runs: number;
  hazard_accuracy: number;
  citation_precision: number;
  safety_compliance_rate: number;
  avg_bbox_citations: number;
  avg_composite_score: number;
  avg_latency_ms: number;
  avg_engine_cost_usd: number;
  avg_judge_cost_usd: number;
}

export interface BenchmarkRow extends BenchmarkGroup {
  pack_id: string;
  engine_id: string;
  synthesis_model: string;
  judge_model: string;
}

export interface BenchmarkSummary {
  total_runs: number;
  recordings_count: number;
  expected_recordings: number;
  adk_summary: BenchmarkGroup;
  baseline_summary: BenchmarkGroup;
  rows: BenchmarkRow[];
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

export interface TranscriptEntry {
  id: string;
  role: "technician" | "copilot" | "barge_in" | "tool" | "system";
  title: string;
  text: string;
  time: string;
}
