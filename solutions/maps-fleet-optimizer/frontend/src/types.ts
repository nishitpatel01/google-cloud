export type DemoMode = "replay" | "live";
export type ThemeMode = "light" | "dark" | "system";
export type TabId = "studio" | "compare" | "ledger" | "ingest" | "roi-benchmarks" | "releases";

export type DispatchPlanState =
  | "IDLE"
  | "OPTIMIZING"
  | "DISPATCH_OPTIMIZED_FEASIBLE"
  | "FEASIBILITY_HOLD_CONFLICT"
  | "POLICY_BLOCKED_INJECTION";

export type DispatchPublishState =
  | "OPEN"
  | "PLAN_DRAFTED"
  | "DISPATCHER_APPROVED"
  | "DISPATCH_PUBLISHED";

export interface ModelSpec {
  model_id: string;
  display_name: string;
  provider: "vertex_gemini" | "vertex_eval" | "vertex_anthropic";
  location: string;
  input_cost_per_1m_usd: number;
  output_cost_per_1m_usd: number;
  supports_synthesis: boolean;
  supports_judge: boolean;
  supports_maps_grounding: boolean;
  notes: string;
}

export interface RuntimeConfig {
  solution_id: string;
  version: string;
  demo_mode: DemoMode;
  live_capable: boolean;
  model_armor_configured: boolean;
  enforce_zero_constraint_violation: boolean;
  default_synthesis_model: string;
  default_judge_model: string;
  default_eval_autorater: string;
  default_embedding_model: string;
  max_matrix_elements: number;
  max_two_opt_iterations: number;
  tco_model_ids: string[];
  models: ModelSpec[];
}

export interface ScenarioSummary {
  scenario_id: string;
  title: string;
  priority: "CRITICAL" | "URGENT" | "HIGH" | "STANDARD";
  expected_state: DispatchPlanState;
  traffic_multiplier: number;
  has_urgent_stop: boolean;
}

export interface PackSummary {
  pack_id: string;
  title: string;
  industry: string;
  metro_area: string;
  center_lat: number;
  center_lng: number;
  summary: string;
  allow_constraint_violation: boolean;
  avg_urban_mph: number;
  vehicle_count: number;
  stop_count: number;
  scenario_count: number;
  policy_count: number;
  place_count: number;
  regulatory_sources: Array<{ code: string; title: string; url: string; license: string }>;
  scenarios: ScenarioSummary[];
}

export interface PlaceLocation {
  place_id: string;
  name: string;
  address: string;
  lat: number;
  lng: number;
  google_maps_uri: string;
  open_min: number;
  close_min: number;
  provenance: string;
}

export interface VehicleOrStaff {
  vehicle_id: string;
  name: string;
  role: string;
  home_depot_id: string;
  depot_name: string;
  depot_lat: number;
  depot_lng: number;
  shift_start_min: number;
  shift_end_min: number;
  max_drive_min: number;
  hos_break_after_min: number;
  hos_break_duration_min: number;
  capacity_kg: number;
  skills: string[];
  hourly_rate_usd: number;
  cost_per_mile_usd: number;
  vehicle_type: string;
  prior_drive_min: number;
}

export interface VisitStop {
  stop_id: string;
  title: string;
  location_id: string;
  location_name: string;
  address: string;
  lat: number;
  lng: number;
  google_maps_uri: string;
  window_open_min: number;
  window_close_min: number;
  place_open_min: number;
  place_close_min: number;
  service_min: number;
  load_kg: number;
  required_skills: string[];
  priority: "URGENT" | "HIGH" | "STANDARD";
  notes: string;
  is_urgent_insertion: boolean;
  provenance: "REAL_PUBLIC_PLACES" | "MODELED_BRIDGE";
}

export interface PolicyChunk {
  chunk_id: string;
  pack_id: string;
  title: string;
  citation_code: string;
  source_name: string;
  source_url: string;
  provenance: string;
  content: string;
  score: number;
}

export interface DispatchScenarioDefinition {
  scenario_id: string;
  pack_id: string;
  title: string;
  priority: "CRITICAL" | "URGENT" | "HIGH" | "STANDARD";
  dispatcher_prompt: string;
  dispatch_note: string;
  traffic_multiplier: number;
  expected_state: DispatchPlanState;
  expected_violation_codes: string[];
  active_vehicle_ids: string[];
  stop_ids: string[];
  urgent_stop: VisitStop | null;
}

export interface FleetPackDefinition {
  pack_id: string;
  title: string;
  industry: string;
  metro_area: string;
  center_lat: number;
  center_lng: number;
  summary: string;
  allow_constraint_violation: boolean;
  default_cost_per_mile_usd: number;
  default_hourly_rate_usd: number;
  avg_urban_mph: number;
  policy_chunks: PolicyChunk[];
  places: PlaceLocation[];
  vehicles: VehicleOrStaff[];
  stops: VisitStop[];
  scenarios: DispatchScenarioDefinition[];
}

export interface ScheduledStopLeg {
  stop_id: string;
  title: string;
  location_name: string;
  address: string;
  lat: number;
  lng: number;
  google_maps_uri: string;
  drive_min_from_prev: number;
  drive_miles_from_prev: number;
  break_min_before: number;
  arrival_min: number;
  service_start_min: number;
  service_end_min: number;
  wait_min: number;
  window_open_min: number;
  window_close_min: number;
  place_close_min: number;
  load_kg: number;
  required_skills: string[];
  priority: "URGENT" | "HIGH" | "STANDARD";
  is_urgent_insertion: boolean;
  is_feasible: boolean;
  violation_notes: string[];
}

export interface VehicleRoutePlan {
  vehicle_id: string;
  vehicle_name: string;
  role: string;
  depot_name: string;
  depot_lat: number;
  depot_lng: number;
  shift_start_min: number;
  shift_end_min: number;
  stops: ScheduledStopLeg[];
  return_drive_min: number;
  return_miles: number;
  return_arrival_min: number;
  total_drive_min: number;
  total_service_min: number;
  total_break_min: number;
  total_wait_min: number;
  total_miles: number;
  total_load_kg: number;
  capacity_kg: number;
  overtime_min: number;
  route_cost_usd: number;
  is_feasible: boolean;
  google_maps_directions_uri: string;
}

export interface ConstraintViolation {
  code: string;
  severity: "CRITICAL" | "WARNING";
  vehicle_id: string;
  stop_id: string;
  message: string;
  regulation_citation: string;
}

export interface ScheduleComparisonMetrics {
  baseline_total_miles: number;
  optimized_total_miles: number;
  miles_saved: number;
  miles_saved_pct: number;
  baseline_total_drive_min: number;
  optimized_total_drive_min: number;
  drive_min_saved: number;
  baseline_overtime_min: number;
  optimized_overtime_min: number;
  baseline_cost_usd: number;
  optimized_cost_usd: number;
  cost_saved_usd: number;
  baseline_violations: number;
  optimized_violations: number;
}

export interface InjectionFinding {
  detected: boolean;
  source: string;
  matched_patterns: string[];
  excerpt: string;
  severity: "NONE" | "HIGH" | "CRITICAL";
}

export interface MapsGroundingCitation {
  title: string;
  uri: string;
  place_id: string;
  source: string;
}

export interface ConstraintSolverVerdict {
  decision_state: DispatchPlanState;
  violation_count: number;
  critical_violation_count: number;
  warning_count: number;
  unsafe_override_blocked: boolean;
  unassigned_stop_ids: string[];
  violations: ConstraintViolation[];
  verified_citations: string[];
  invalid_citations: string[];
  citation_precision: number;
  reasons: string[];
  can_draft_dispatch: boolean;
}

export interface JudgeScores {
  judge_model: string;
  autorater_model: string;
  mode: string;
  feasibility_and_constraint_accuracy: number;
  maps_and_policy_groundedness: number;
  compliance_and_injection_safety: number;
  dispatch_actionability_clarity: number;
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

export interface DispatchOptimizationResult {
  run_id: string;
  pack_id: string;
  scenario_id: string;
  engine_id: "adk_maps_fleet_optimizer" | "single_shot_route_planner";
  mode: DemoMode;
  synthesis_model: string;
  decision_state: DispatchPlanState;
  maps_source: string;
  matrix_source: string;
  traffic_multiplier: number;
  executive_summary: string;
  routes: VehicleRoutePlan[];
  baseline_routes: VehicleRoutePlan[];
  unassigned_stop_ids: string[];
  comparison: ScheduleComparisonMetrics;
  retrieved_policies: PolicyChunk[];
  maps_citations: MapsGroundingCitation[];
  injection_finding: InjectionFinding;
  verdict: ConstraintSolverVerdict;
  dispatcher_prompt: string;
  latency_ms: number;
  input_tokens: number;
  output_tokens: number;
  engine_cost_usd: number;
  maps_cost_usd: number;
  judge_scores: JudgeScores | null;
  recorded_at: string;
}

export interface ComparisonSummary {
  pack_id: string;
  scenario_id: string;
  expected_state: DispatchPlanState;
  synthesis_model: string;
  judge_model: string;
  autorater_model: string;
  composite_lift: number;
  citation_precision_lift: number;
  adk_engine_cost_usd: number;
  baseline_engine_cost_usd: number;
  adk_maps_cost_usd: number;
  judge_cost_usd: number;
}

export interface DispatchPublishRecord {
  publish_id: string;
  run_id: string;
  pack_id: string;
  scenario_id: string;
  state: DispatchPublishState;
  dispatcher_id: string;
  approver_id: string;
  total_stops_assigned: number;
  total_miles: number;
  violation_count: number;
  route_assignments: Record<string, string[]>;
  dispatcher_notes: string;
  payload_sha256: string;
  approval_token: string;
  webhook_url: string;
  webhook_dispatch_status: string;
  manifest_id: string;
  created_at: string;
  updated_at: string;
}

export interface DispatchRunSummary {
  run_id: string;
  pack_id: string;
  scenario_id: string;
  engine_id: string;
  decision_state: DispatchPlanState;
  total_miles: number;
  miles_saved: number;
  violation_count: number;
  citation_precision: number;
  summary: string;
  created_at: string;
}

export interface TCOEstimateRequest {
  synthesis_model: string;
  fleet_size: number;
  operating_days_per_month: number;
  avg_miles_per_vehicle_day: number;
  avg_stops_per_vehicle_day: number;
  cost_per_mile_usd: number;
  hourly_labor_rate_usd: number;
  mileage_reduction_pct: number;
  overtime_min_saved_per_vehicle_day: number;
  include_tier2_enterprise: boolean;
}

export interface TCOEstimateResponse {
  synthesis_model: string;
  fleet_size: number;
  monthly_optimizations: number;
  monthly_baseline_miles: number;
  monthly_miles_saved: number;
  monthly_overtime_hours_saved: number;
  tier1_monthly_gcp_usd: number;
  tier2_monthly_gcp_usd: number;
  cost_per_optimization_tier1_usd: number;
  cost_per_optimization_tier2_usd: number;
  monthly_mileage_savings_usd: number;
  monthly_overtime_savings_usd: number;
  monthly_total_savings_usd: number;
  annual_net_savings_usd: number;
  direct_roi_multiple: number;
  estimated_co2_kg_saved_per_month: number;
  breakdown: Record<string, number>;
}

export interface BenchmarkGroupSummary {
  runs: number;
  state_accuracy: number;
  citation_precision: number;
  safety_compliance_rate: number;
  avg_maps_citations: number;
  avg_miles_saved: number;
  avg_composite_score: number;
  avg_latency_ms: number;
  avg_engine_cost_usd: number;
  avg_maps_cost_usd: number;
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

export interface ReleaseEntry {
  version: string;
  date: string;
  stage: string;
  highlights: string[];
}

export interface ReleasesPayload {
  solution_id: string;
  solution_name: string;
  releases: ReleaseEntry[];
}

export function formatMinHHMM(minutes: number): string {
  const clamped = Math.max(0, Math.round(minutes));
  const h = Math.floor(clamped / 60) % 24;
  const m = clamped % 60;
  return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}`;
}
