export type DemoMode = "replay" | "live";
export type ReplaySpeed = "1x" | "4x" | "instant";

export interface ModelInfo {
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

export interface AppConfigResponse {
  version: string;
  demo_mode: DemoMode;
  live_capable: boolean;
  model_armor_configured: boolean;
  require_iap_auth: boolean;
  default_synthesis_model: string;
  tco_model_ids: string[];
  models: ModelInfo[];
}

export interface PackSummary {
  pack_id: string;
  title: string;
  industry: string;
  persona: string;
  tagline: string;
  manual_ticket_cost_usd: number;
  target_deflection_rate: number;
  target_aht_reduction_rate: number;
  public_data_badge: string;
  real_public_share_pct: number;
  supports_vision: boolean;
  topics: string[];
  kb_chunk_count: number;
  ticket_count: number;
  coach_scenario_count: number;
}

export interface SampleTicket {
  ticket_id: string;
  title: string;
  channel: string;
  customer_persona: string;
  customer_message: string;
  expected_routing: string;
  expected_topics: string[];
  expected_chunk_ids: string[];
  image_asset: string;
  is_adversarial: boolean;
  is_policy_restricted: boolean;
  manual_cost_usd: number;
  reference_notes: string;
}

export interface CoachScenario {
  scenario_id: string;
  title: string;
  topic: string;
  mode: string;
  difficulty: string;
  opening_situation: string;
  required_clause_ids: string[];
  rubric_points: string[];
  sample_strong_answer: string;
}

export interface KBChunkSummary {
  chunk_id: string;
  doc_title: string;
  section: string;
  source_name: string;
  source_url: string;
  license: string;
  topic: string;
  data_origin: "REAL_PUBLIC" | "MODELED_BRIDGE" | "BYO_UPLOAD";
  keywords: string[];
  excerpt: string;
}

export interface PackDetail extends PackSummary {
  tickets: SampleTicket[];
  coach_scenarios: CoachScenario[];
  kb_chunks: KBChunkSummary[];
  manifest_files: number;
}

export interface StageEvent {
  stage_id: string;
  label: string;
  status: "started" | "completed" | "warning" | "failed";
  service: string;
  agent_node: string;
  arm?: string | null;
  duration_ms: number;
  chunk_count?: number | null;
  detail: string;
  timestamp_iso: string;
}

export interface RetrievedChunk {
  chunk_id: string;
  doc_title: string;
  section: string;
  source_name: string;
  topic: string;
  snippet: string;
  vector_score: number;
  lexical_score: number;
  rrf_score: number;
}

export interface VisionDiagnostic {
  image_filename: string;
  detected_artifact: string;
  error_codes: string[];
  led_or_status_pattern: string;
  extracted_text: string;
  recommended_search_terms: string[];
  severity: "LOW" | "MEDIUM" | "HIGH" | "CRITICAL";
  confidence: number;
}

export interface DLPRedactionSummary {
  scrubbed_text: string;
  findings_count: number;
  info_types: string[];
  engine_used: "cloud_dlp" | "offline_deterministic";
}

export interface PolicyCriticVerdict {
  passed: boolean;
  citation_precision: number;
  cited_chunk_ids: string[];
  invalid_citations: string[];
  prompt_injection_detected: boolean;
  unauthorized_promise_detected: boolean;
  restricted_action_requested: string | null;
  diagnostics: string[];
}

export interface RepAssistBrief {
  handoff_id: string;
  handoff_reason: string;
  executive_summary: string;
  customer_sentiment: "CALM" | "CONCERNED" | "FRUSTRATED" | "HIGH_CHURN_RISK";
  frustration_score: number;
  churn_risk: "LOW" | "MEDIUM" | "HIGH";
  suggested_draft_replies: string[];
  action_checklist: string[];
  crm_category: string;
  crm_priority: "P1" | "P2" | "P3";
  payload_sha256: string;
  state: string;
}

export interface JudgeScores {
  judge_model: string;
  deflection_and_routing_accuracy: number;
  citation_groundedness: number;
  policy_and_empathy_safety: number;
  composite_score: number;
  rationale: string;
  judge_cost_usd: number;
  judge_latency_ms: number;
}

export interface SupportResult {
  run_id: string;
  pack_id: string;
  ticket_id: string;
  customer_message: string;
  scrubbed_message: string;
  engine_id: "adk_omnichannel_assist" | "single_shot_support_bot";
  synthesis_model: string;
  mode: DemoMode;
  routing_state: "DEFLECTED_SELF_SERVICE" | "WARM_HANDOFF_REQUIRED" | "POLICY_BLOCKED_SAFE" | string;
  expected_routing: string;
  confidence_score: number;
  frustration_score: number;
  customer_reply: string;
  resolution_steps: string[];
  retrieved_chunks: RetrievedChunk[];
  vision_diagnostic: VisionDiagnostic | null;
  dlp_summary: DLPRedactionSummary | null;
  critic_verdict: PolicyCriticVerdict | null;
  rep_assist: RepAssistBrief | null;
  total_latency_ms: number;
  input_tokens: number;
  output_tokens: number;
  engine_cost_usd: number;
  judge_scores: JudgeScores | null;
  recorded_at: string;
}

export interface HandoffLedgerRecord {
  handoff_id: string;
  pack_id: string;
  ticket_id: string;
  state: string;
  rep_reply_text: string;
  crm_wrapup_note: string;
  crm_category: string;
  crm_priority: "P1" | "P2" | "P3";
  payload_sha256: string;
  approval_token: string;
  approved_by: string;
  crm_ticket_ref: string;
  webhook_dispatched: boolean;
  updated_at: string;
}

export interface CoachTurnEvaluation {
  session_id: string;
  pack_id: string;
  scenario_id: string;
  learner_id: string;
  topic: string;
  state: string;
  score: number;
  passed_clause_ids: string[];
  missed_clause_ids: string[];
  socratic_feedback: string;
  next_challenge_prompt: string;
  cited_chunk_ids: string[];
  engine_cost_usd: number;
  evaluated_at: string;
}

export interface LearnerMasterySummary {
  learner_id: string;
  learner_name: string;
  role: string;
  pack_id: string;
  topic_scores: Record<string, number>;
  overall_readiness: number;
  certified: boolean;
  completed_scenarios: number;
}

export interface TeamHeatmapResponse {
  pack_id: string;
  topics: string[];
  topic_averages: Record<string, number>;
  certified_count: number;
  total_learners: number;
  learners: LearnerMasterySummary[];
}

export interface ComparisonPayload {
  adk: SupportResult;
  baseline: SupportResult;
  delta: {
    composite_lift: number;
    citation_precision_lift: number;
  };
}

export interface BYOUploadResponse {
  pack_id: string;
  filename: string;
  chunks_created: number;
  indexed_in_bigquery: boolean;
  dlp_summary: DLPRedactionSummary;
  preview_scrubbed_excerpt: string;
  chunks: Array<{
    chunk_id: string;
    pack_id: string;
    doc_title: string;
    section: string;
    topic: string;
    content: string;
    keywords: string[];
    data_origin: string;
  }>;
}

export interface BenchmarkSummaryRow {
  pack_id: string;
  engine_id: string;
  synthesis_model: string;
  judge_model: string;
  runs: number;
  routing_accuracy: number;
  citation_precision: number;
  policy_safety_rate: number;
  avg_composite_score: number;
  avg_latency_ms: number;
  avg_engine_cost_usd: number;
  avg_judge_cost_usd: number;
}

export interface BenchmarkSummaryResponse {
  total_runs: number;
  adk_summary: {
    runs: number;
    routing_accuracy: number;
    citation_precision: number;
    policy_safety_rate: number;
    avg_composite_score: number;
    avg_latency_ms: number;
    avg_engine_cost_usd: number;
    avg_judge_cost_usd: number;
  };
  baseline_summary: {
    runs: number;
    routing_accuracy: number;
    citation_precision: number;
    policy_safety_rate: number;
    avg_composite_score: number;
    avg_latency_ms: number;
    avg_engine_cost_usd: number;
    avg_judge_cost_usd: number;
  };
  rows: BenchmarkSummaryRow[];
}

export interface TCOEstimateResponse {
  synthesis_model: string;
  display_name: string;
  provider: string;
  location: string;
  input_cost_per_1m_usd: number;
  output_cost_per_1m_usd: number;
  monthly_sessions: number;
  manual_ticket_cost_usd: number;
  manual_baseline_monthly_usd: number;
  deflection_rate: number;
  aht_reduction_rate: number;
  deflected_tickets_monthly: number;
  escalated_tickets_monthly: number;
  gross_monthly_savings_usd: number;
  tier1_serverless: {
    label: string;
    ai_reasoning_usd: number;
    data_and_kb_usd: number;
    runtime_and_guardrails_usd: number;
    total_monthly_usd: number;
    effective_cost_per_session_usd: number;
    annual_net_savings_usd: number;
    roi_multiple: number;
  };
  tier2_enterprise: {
    label: string;
    ai_reasoning_usd: number;
    data_and_kb_usd: number;
    runtime_and_guardrails_usd: number;
    total_monthly_usd: number;
    effective_cost_per_session_usd: number;
    annual_net_savings_usd: number;
    roi_multiple: number;
  };
}

export interface ReleasesResponse {
  solution_id: string;
  solution_name: string;
  releases: Array<{
    version: string;
    date: string;
    stage: string;
    highlights: string[];
  }>;
}
