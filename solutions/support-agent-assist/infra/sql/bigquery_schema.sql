-- ACC-03 Omnichannel Support Deflection, Live Agent Assist & SOP Mastery Coach
-- BigQuery Schema DDL (Tier-1 Serverless Hybrid Vector + Lexical Search & Analytics)

CREATE SCHEMA IF NOT EXISTS `{{PROJECT_ID}}.{{DATASET_ID}}`
OPTIONS (
  location = '{{BQ_LOCATION}}',
  description = 'ACC-03 Support KB embeddings, deflection analytics, competency heatmaps, and CRM wrap-up audit'
);

-- 1. Grounded Knowledge Base & SOP Chunks with gemini-embedding-2 (3072-d) vectors
CREATE TABLE IF NOT EXISTS `{{PROJECT_ID}}.{{DATASET_ID}}.kb_chunks` (
  chunk_id STRING NOT NULL,
  pack_id STRING NOT NULL,
  doc_title STRING NOT NULL,
  section STRING NOT NULL,
  source_name STRING NOT NULL,
  source_url STRING,
  license STRING,
  topic STRING NOT NULL,
  content STRING NOT NULL,
  keywords ARRAY<STRING>,
  data_origin STRING NOT NULL,
  embedding ARRAY<FLOAT64>,
  updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP()
)
CLUSTER BY pack_id, topic
OPTIONS (
  description = 'Grounded public & BYO KB/SOP chunks backing BigQuery Hybrid Vector + Lexical RRF retrieval'
);

-- 2. Omnichannel Support Deflection & Warm-Handoff Telemetry
CREATE TABLE IF NOT EXISTS `{{PROJECT_ID}}.{{DATASET_ID}}.support_analytics` (
  run_id STRING NOT NULL,
  pack_id STRING NOT NULL,
  ticket_id STRING NOT NULL,
  engine_id STRING NOT NULL,
  synthesis_model STRING NOT NULL,
  routing_state STRING NOT NULL,
  confidence_score FLOAT64,
  frustration_score FLOAT64,
  citation_precision FLOAT64,
  used_vision BOOL,
  dlp_findings_count INT64,
  prompt_injection_detected BOOL,
  latency_ms INT64,
  engine_cost_usd FLOAT64,
  recorded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP()
)
PARTITION BY DATE(recorded_at)
CLUSTER BY pack_id, routing_state
OPTIONS (
  description = 'Deflection rate, warm-handoff calibration, latency, and FinOps cost telemetry'
);

-- 3. Adaptive SOP Mastery Coach Competency Scores (Manager Readiness Heatmap)
CREATE TABLE IF NOT EXISTS `{{PROJECT_ID}}.{{DATASET_ID}}.competency_scores` (
  session_id STRING NOT NULL,
  pack_id STRING NOT NULL,
  scenario_id STRING NOT NULL,
  learner_id STRING NOT NULL,
  learner_name STRING NOT NULL,
  learner_role STRING NOT NULL,
  topic STRING NOT NULL,
  score FLOAT64 NOT NULL,
  certified BOOL NOT NULL,
  passed_clauses ARRAY<STRING>,
  missed_clauses ARRAY<STRING>,
  evaluated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP()
)
PARTITION BY DATE(evaluated_at)
CLUSTER BY pack_id, learner_id, topic
OPTIONS (
  description = 'Per-learner SOP mastery evaluations powering the Manager Readiness Heatmap'
);

-- 4. Immutable Two-Click Rep Assist & CRM Wrap-Up Audit Log
CREATE TABLE IF NOT EXISTS `{{PROJECT_ID}}.{{DATASET_ID}}.crm_wrapup_audit` (
  handoff_id STRING NOT NULL,
  pack_id STRING NOT NULL,
  ticket_id STRING NOT NULL,
  state STRING NOT NULL,
  crm_category STRING,
  crm_priority STRING,
  payload_sha256 STRING NOT NULL,
  approved_by STRING NOT NULL,
  crm_ticket_ref STRING,
  webhook_dispatched BOOL,
  logged_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP()
)
PARTITION BY DATE(logged_at)
CLUSTER BY pack_id, state
OPTIONS (
  description = 'Immutable audit trail of human-approved Rep Assist wrap-ups and escalations'
);
