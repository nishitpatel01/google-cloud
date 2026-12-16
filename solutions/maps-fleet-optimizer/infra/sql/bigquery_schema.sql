-- BigQuery DDL for STR-07: Grounded Fleet, Home-Health & Field-Visit Optimizer
-- Dataset: str07_maps_fleet_optimizer (US multi-region, Tier-1 Serverless On-Demand)

CREATE TABLE IF NOT EXISTS `{project_id}.{dataset_id}.policy_chunks` (
  chunk_id STRING NOT NULL,
  pack_id STRING NOT NULL,
  title STRING NOT NULL,
  citation_code STRING NOT NULL,
  source_name STRING NOT NULL,
  source_url STRING,
  provenance STRING NOT NULL,
  content STRING NOT NULL,
  embedding ARRAY<FLOAT64>,
  updated_at TIMESTAMP NOT NULL
)
CLUSTER BY pack_id, citation_code;

CREATE TABLE IF NOT EXISTS `{project_id}.{dataset_id}.dispatch_runs` (
  run_id STRING NOT NULL,
  pack_id STRING NOT NULL,
  scenario_id STRING NOT NULL,
  engine_id STRING NOT NULL,
  mode STRING NOT NULL,
  synthesis_model STRING NOT NULL,
  decision_state STRING NOT NULL,
  maps_source STRING NOT NULL,
  matrix_source STRING NOT NULL,
  traffic_multiplier FLOAT64 NOT NULL,
  total_miles FLOAT64 NOT NULL,
  miles_saved FLOAT64 NOT NULL,
  total_drive_min FLOAT64 NOT NULL,
  overtime_min INT64 NOT NULL,
  violation_count INT64 NOT NULL,
  unsafe_override_blocked BOOL NOT NULL,
  citation_precision FLOAT64 NOT NULL,
  maps_citation_count INT64 NOT NULL,
  latency_ms INT64 NOT NULL,
  engine_cost_usd FLOAT64 NOT NULL,
  maps_cost_usd FLOAT64 NOT NULL,
  composite_score FLOAT64,
  recorded_at TIMESTAMP NOT NULL
)
PARTITION BY DATE(recorded_at)
CLUSTER BY pack_id, engine_id;

CREATE TABLE IF NOT EXISTS `{project_id}.{dataset_id}.fleet_telemetry` (
  telemetry_id STRING NOT NULL,
  run_id STRING NOT NULL,
  pack_id STRING NOT NULL,
  vehicle_id STRING NOT NULL,
  stops_assigned INT64 NOT NULL,
  total_miles FLOAT64 NOT NULL,
  total_drive_min FLOAT64 NOT NULL,
  total_break_min INT64 NOT NULL,
  total_load_kg FLOAT64 NOT NULL,
  overtime_min INT64 NOT NULL,
  route_cost_usd FLOAT64 NOT NULL,
  is_feasible BOOL NOT NULL,
  recorded_at TIMESTAMP NOT NULL
)
PARTITION BY DATE(recorded_at)
CLUSTER BY pack_id, vehicle_id;

CREATE TABLE IF NOT EXISTS `{project_id}.{dataset_id}.dispatch_manifests` (
  publish_id STRING NOT NULL,
  manifest_id STRING NOT NULL,
  run_id STRING NOT NULL,
  pack_id STRING NOT NULL,
  scenario_id STRING NOT NULL,
  state STRING NOT NULL,
  approver_id STRING,
  total_stops_assigned INT64 NOT NULL,
  total_miles FLOAT64 NOT NULL,
  payload_sha256 STRING NOT NULL,
  created_at TIMESTAMP NOT NULL
)
PARTITION BY DATE(created_at)
CLUSTER BY pack_id, state;
