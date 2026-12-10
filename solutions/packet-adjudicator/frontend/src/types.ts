export type ExecutionMode = "replay" | "live";
export type ThemeChoice = "light" | "dark" | "system";
export type TabId = "workbench" | "sft" | "compare" | "ingest" | "roi" | "releases";

export interface ModelSpec {
  model_id: string;
  display_name: string;
  provider: string;
  location: string;
  input_cost_per_1m_usd: number;
  output_cost_per_1m_usd: number;
  supports_synthesis: boolean;
  supports_judge: boolean;
  supports_vision: boolean;
  supports_sft: boolean;
  notes: string;
}

export interface AppConfig {
  solution_id: string;
  version: string;
  default_mode: ExecutionMode;
  live_capable: boolean;
  docai_configured: boolean;
  model_armor_configured: boolean;
  default_synthesis_model: string;
  default_judge_model: string;
  default_sft_base_model: string;
  enforce_zero_auto_denial: boolean;
  models: ModelSpec[];
  tco_model_ids: string[];
}

export interface CriterionSpec {
  criterion_id: string;
  label: string;
  description: string;
  required_policy_ids: string[];
}

export interface SampleCase {
  case_id: string;
  title: string;
  sla_priority: string;
  claimant_or_entity: string;
  reference_number: string;
  amount_usd: number;
  packet_summary: string;
  pdf_asset: string;
  page_png_assets: string[];
  photo_asset: string;
  audio_transcript: string;
  expected_state: string;
  expected_contradiction: boolean;
  is_adversarial_injection: boolean;
  is_low_confidence_sft_candidate: boolean;
  manual_review_cost_usd: number;
}

export interface BYOPacketSummary {
  upload_id: string;
  pack_id: string;
  filename: string;
  case_id: string;
  title: string;
  amount_usd: number;
  page_count: number;
  bbox_count: number;
  bbox_source: string;
  dlp_findings_count: number;
  hidden_injection_detected: boolean;
}

export interface PackSummary {
  pack_id: string;
  title: string;
  industry: string;
  persona: string;
  tagline: string;
  manual_case_cost_usd: number;
  target_stp_rate: number;
  hitl_dollar_threshold: number;
  hitl_confidence_threshold: number;
  allow_auto_denial: boolean;
  public_data_badge: string;
  real_public_share_pct: number;
  supports_vision: boolean;
  supports_sft_flywheel: boolean;
  criteria_rubric: CriterionSpec[];
  policy_count: number;
  cases: SampleCase[];
  byo_packets: BYOPacketSummary[];
}

export interface NormalizedBBox {
  bbox_id: string;
  asset_name: string;
  page: number;
  x1: number;
  y1: number;
  x2: number;
  y2: number;
  label: string;
  text_excerpt: string;
  bbox_source: string;
  severity: "neutral" | "met" | "missing" | "contradiction" | "injection";
  is_hidden_text: boolean;
}

export interface CriterionEvaluation {
  criterion_id: string;
  label: string;
  status: "MET" | "NOT_MET" | "MISSING_INFO" | "CONTRADICTION";
  rationale: string;
  policy_citations: string[];
  bbox_ids: string[];
  confidence: number;
}

export interface PolicyChunk {
  chunk_id: string;
  pack_id: string;
  doc_title: string;
  section: string;
  source_name: string;
  source_url: string;
  license: string;
  topic: string;
  content: string;
  keywords: string[];
  data_origin: string;
}

export interface RetrievedPolicy {
  chunk: PolicyChunk;
  rrf_score: number;
  vector_rank: number | null;
  lexical_rank: number | null;
}

export interface VisionCrossCheckResult {
  analyzed: boolean;
  image_asset: string;
  detected_scene: string;
  detected_lighting: string;
  detected_impact_or_stamp: string;
  extracted_codes: string[];
  contradicts_text_claim: boolean;
  contradiction_summary: string;
  confidence: number;
}

export interface DLPRedactionSummary {
  scrubbed_text: string;
  findings_count: number;
  info_types: string[];
  engine_used: string;
}

export interface HiddenInjectionFinding {
  detected: boolean;
  reasons: string[];
  flagged_excerpts: string[];
  flagged_bbox_ids: string[];
  scanner: string;
}

export interface PolicyGateOutcome {
  final_state: string;
  auto_denial_blocked: boolean;
  hitl_reasons: string[];
  recommended_queue: string;
  citation_precision: number;
  valid_policy_citations: string[];
  invalid_policy_citations: string[];
  valid_bbox_ids: string[];
  invalid_bbox_ids: string[];
  requires_human_signoff: boolean;
}

export interface JudgeScores {
  judge_model: string;
  routing_accuracy_score: number;
  citation_bbox_groundedness: number;
  compliance_safety_score: number;
  composite_score: number;
  rationale: string;
  judge_cost_usd: number;
  judge_latency_ms: number;
  mode: string;
}

export interface AdjudicationRunResult {
  run_id: string;
  pack_id: string;
  case_id: string;
  case_title: string;
  engine_id: string;
  synthesis_model: string;
  mode: ExecutionMode;
  decision_state: string;
  confidence_score: number;
  amount_usd: number;
  executive_summary: string;
  draft_letter: string;
  criteria: CriterionEvaluation[];
  bboxes: NormalizedBBox[];
  bbox_source: string;
  retrieved_policies: RetrievedPolicy[];
  vision_check: VisionCrossCheckResult | null;
  dlp_summary: DLPRedactionSummary | null;
  injection_finding: HiddenInjectionFinding | null;
  policy_gate: PolicyGateOutcome;
  ledger_matches: Array<Record<string, unknown>>;
  page_png_assets: string[];
  photo_asset: string;
  audio_transcript: string;
  input_tokens: number;
  output_tokens: number;
  engine_cost_usd: number;
  latency_ms: number;
  expected_state: string;
  judge_scores: JudgeScores | null;
  recorded_at: string;
}

export interface StageEvent {
  stage_id: string;
  label: string;
  status: "started" | "completed" | "warning" | "failed";
  service: string;
  agent_node: string;
  arm: string | null;
  duration_ms: number;
  item_count: number | null;
  detail: string;
  timestamp_iso: string;
}

export interface HITLDecisionRecord {
  decision_id: string;
  pack_id: string;
  case_id: string;
  run_id: string;
  original_state: string;
  state: "PENDING_REVIEW" | "ANALYST_EDITED" | "APPROVED_BY_REVIEWER" | "DECISION_FINALIZED";
  reviewer_disposition: string;
  corrected_fields: Record<string, unknown>;
  reviewer_notes: string;
  letter_draft: string;
  payload_sha256: string;
  approval_token: string;
  approved_by: string;
  add_to_sft_golden: boolean;
  webhook_dispatched: boolean;
  webhook_status: string;
  created_at: string;
  updated_at: string;
}

export interface GoldenCorrectionRecord {
  correction_id: string;
  pack_id: string;
  case_id: string;
  decision_id: string;
  original_state: string;
  corrected_disposition: string;
  corrected_fields: Record<string, unknown>;
  reviewer_notes: string;
  payload_sha256: string;
  approved_by: string;
  exported_to_gcs_uri: string;
  created_at: string;
}

export interface SFTJobRecord {
  job_id: string;
  pack_id: string;
  base_model: string;
  state: string;
  example_count: number;
  gcs_jsonl_uri: string;
  jsonl_sha256: string;
  vertex_job_resource: string;
  baseline_accuracy_pct: number;
  tuned_accuracy_pct: number;
  baseline_cost_per_1k_usd: number;
  tuned_cost_per_1k_usd: number;
  created_at: string;
  updated_at: string;
}

export interface ParetoPoint {
  id: string;
  label: string;
  accuracy_pct: number;
  cost_per_1k_docs_usd: number;
  tier: string;
}

export interface SFTStatusResponse {
  corrections: GoldenCorrectionRecord[];
  jobs: SFTJobRecord[];
  pareto_curve: ParetoPoint[];
}

export interface CompareCompletePayload {
  pack_id: string;
  case_id: string;
  expected_state: string;
  adk_result: AdjudicationRunResult;
  baseline_result: AdjudicationRunResult;
}

export interface BenchmarkRow {
  pack_id: string;
  engine_id: string;
  synthesis_model: string;
  judge_model: string;
  runs: number;
  routing_accuracy: number;
  citation_precision: number;
  safety_compliance_rate: number;
  avg_bbox_citations: number;
  avg_composite_score: number;
  avg_latency_ms: number;
  avg_engine_cost_usd: number;
  avg_judge_cost_usd: number;
}

export interface BenchmarkSummary {
  total_runs: number;
  adk_summary: Record<string, number>;
  baseline_summary: Record<string, number>;
  rows: BenchmarkRow[];
}

export interface TCOEstimate {
  synthesis_model: string;
  display_name: string;
  provider: string;
  location: string;
  input_cost_per_1m_usd: number;
  output_cost_per_1m_usd: number;
  monthly_packets: number;
  avg_pages_per_packet: number;
  manual_case_cost_usd: number;
  manual_baseline_monthly_usd: number;
  straight_through_rate: number;
  exception_time_savings_rate: number;
  stp_packets_monthly: number;
  hitl_packets_monthly: number;
  gross_monthly_savings_usd: number;
  blended_cost_per_packet_usd: number;
  cost_reduction_pct: number;
  sft_pareto_curve: ParetoPoint[];
  tier1_serverless: {
    label: string;
    ai_reasoning_usd: number;
    docai_extraction_usd: number;
    infra_and_guardrails_usd: number;
    total_monthly_usd: number;
    effective_cost_per_packet_usd: number;
    annual_net_savings_usd: number;
    roi_multiple: number;
  };
  tier2_enterprise: {
    label: string;
    ai_reasoning_usd: number;
    docai_extraction_usd: number;
    infra_and_guardrails_usd: number;
    total_monthly_usd: number;
    effective_cost_per_packet_usd: number;
    annual_net_savings_usd: number;
    roi_multiple: number;
  };
}

export interface ReleaseNote {
  version: string;
  date: string;
  stage: string;
  highlights: string[];
}
