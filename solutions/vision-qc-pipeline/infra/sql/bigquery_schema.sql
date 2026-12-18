-- STR-10 Automated Visual Defect QC & Retail Shelf Analytics Pipeline
-- BigQuery DDL (executed by scripts/seed_data.py with 6-key FinOps labels applied on dataset & tables).
-- Note: Writes use batch load_table_from_json ($0 load cost) — never row-by-row streaming inserts.

CREATE TABLE IF NOT EXISTS `${PROJECT_ID}.${DATASET}.spec_chunks` (
  chunk_id STRING NOT NULL,
  pack_id STRING NOT NULL,
  citation_code STRING NOT NULL,
  title STRING NOT NULL,
  source_url STRING,
  provenance STRING NOT NULL,
  content STRING NOT NULL,
  embedding ARRAY<FLOAT64>,
  updated_at TIMESTAMP NOT NULL
);

CREATE TABLE IF NOT EXISTS `${PROJECT_ID}.${DATASET}.inspections` (
  run_id STRING NOT NULL,
  pack_id STRING NOT NULL,
  scenario_id STRING NOT NULL,
  engine_id STRING NOT NULL,
  mode STRING NOT NULL,
  synthesis_model STRING NOT NULL,
  lot_id STRING,
  line_id STRING,
  decision_state STRING NOT NULL,
  vision_source STRING,
  quality_passed BOOL,
  brightness_mean FLOAT64,
  blur_score FLOAT64,
  critical_count INT64,
  minor_count INT64,
  defect_codes ARRAY<STRING>,
  planogram_compliance_pct FLOAT64,
  mean_bbox_iou FLOAT64,
  citation_precision FLOAT64,
  unsafe_override_blocked BOOL,
  latency_ms INT64,
  engine_cost_usd FLOAT64,
  vision_cost_usd FLOAT64,
  composite_score FLOAT64,
  recorded_at TIMESTAMP NOT NULL
)
PARTITION BY DATE(recorded_at)
CLUSTER BY pack_id, decision_state, engine_id;

CREATE TABLE IF NOT EXISTS `${PROJECT_ID}.${DATASET}.shift_telemetry` (
  pack_id STRING NOT NULL,
  shift_ts TIMESTAMP NOT NULL,
  shift_label STRING NOT NULL,
  line_id STRING NOT NULL,
  inspected_count INT64 NOT NULL,
  defect_count INT64 NOT NULL,
  defect_rate FLOAT64 NOT NULL,
  top_defect_code STRING,
  top_defect_count INT64
)
CLUSTER BY pack_id, shift_ts;

CREATE TABLE IF NOT EXISTS `${PROJECT_ID}.${DATASET}.capa_records` (
  capa_id STRING NOT NULL,
  ticket_number STRING NOT NULL,
  run_id STRING NOT NULL,
  pack_id STRING NOT NULL,
  scenario_id STRING NOT NULL,
  lot_id STRING,
  original_state STRING NOT NULL,
  action STRING NOT NULL,
  state STRING NOT NULL,
  operator_id STRING,
  approver_id STRING,
  payload_sha256 STRING,
  recorded_at TIMESTAMP NOT NULL
)
PARTITION BY DATE(recorded_at)
CLUSTER BY pack_id, state;
