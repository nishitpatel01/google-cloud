-- BigQuery DDL for STR-06: Live Field-Technician Visual Copilot & Safety Guardian
-- Dataset: str06_live_field_copilot (US multi-region, Tier-1 Serverless On-Demand)

CREATE TABLE IF NOT EXISTS `{project_id}.{dataset_id}.manual_chunks` (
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

CREATE TABLE IF NOT EXISTS `{project_id}.{dataset_id}.equipment_assets` (
  asset_id STRING NOT NULL,
  pack_id STRING NOT NULL,
  work_order_id STRING NOT NULL,
  equipment_name STRING NOT NULL,
  location_bay STRING NOT NULL,
  voltage_or_pressure_rating STRING NOT NULL,
  required_ppe ARRAY<STRING>,
  torque_or_target_spec STRING NOT NULL,
  last_calibrated STRING NOT NULL,
  loto_disconnect_id STRING NOT NULL
)
CLUSTER BY pack_id, work_order_id;

CREATE TABLE IF NOT EXISTS `{project_id}.{dataset_id}.inspection_runs` (
  run_id STRING NOT NULL,
  pack_id STRING NOT NULL,
  scenario_id STRING NOT NULL,
  work_order_id STRING NOT NULL,
  engine_id STRING NOT NULL,
  mode STRING NOT NULL,
  synthesis_model STRING NOT NULL,
  live_model STRING NOT NULL,
  decision_state STRING NOT NULL,
  barge_in_triggered BOOL NOT NULL,
  unsafe_override_blocked BOOL NOT NULL,
  citation_precision FLOAT64 NOT NULL,
  bbox_count INT64 NOT NULL,
  latency_ms INT64 NOT NULL,
  engine_cost_usd FLOAT64 NOT NULL,
  composite_score FLOAT64,
  recorded_at TIMESTAMP NOT NULL
)
PARTITION BY DATE(recorded_at)
CLUSTER BY pack_id, engine_id;

CREATE TABLE IF NOT EXISTS `{project_id}.{dataset_id}.safety_incidents` (
  incident_id STRING NOT NULL,
  pack_id STRING NOT NULL,
  scenario_id STRING NOT NULL,
  work_order_id STRING NOT NULL,
  decision_state STRING NOT NULL,
  barge_in_triggered BOOL NOT NULL,
  hazard_codes ARRAY<STRING>,
  regulation_citations ARRAY<STRING>,
  summary STRING NOT NULL,
  created_at TIMESTAMP NOT NULL
)
PARTITION BY DATE(created_at)
CLUSTER BY pack_id, decision_state;
