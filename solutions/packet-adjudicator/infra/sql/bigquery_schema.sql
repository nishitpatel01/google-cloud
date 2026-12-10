-- ACC-01 Multimodal Packet, Claim & Policy Adjudication Accelerator
-- BigQuery Schema DDL (Tier-1 Serverless Policy RAG, Ledger, Adjudication Telemetry & Active-Learning SFT)

CREATE SCHEMA IF NOT EXISTS `{{PROJECT_ID}}.{{DATASET_ID}}`
OPTIONS (
  location = '{{BQ_LOCATION}}',
  description = 'ACC-01 policy vector index, transaction ledger, multimodal adjudication telemetry, and SFT golden corrections'
);

-- 1. Grounded Federal Regulation & Policy Chunks with gemini-embedding-2 (3072-d) vectors
CREATE TABLE IF NOT EXISTS `{{PROJECT_ID}}.{{DATASET_ID}}.policy_chunks` (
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
  description = 'Grounded public eCFR & BYO policy clauses backing BigQuery Hybrid Vector + Lexical RRF search'
);

-- 2. Structured Transaction / Prior Auth / Claim / Customs Reference Ledger
CREATE TABLE IF NOT EXISTS `{{PROJECT_ID}}.{{DATASET_ID}}.transactions_ledger` (
  record_id STRING NOT NULL,
  pack_id STRING NOT NULL,
  case_id STRING NOT NULL,
  entity_name STRING NOT NULL,
  reference_code STRING NOT NULL,
  amount_usd FLOAT64,
  currency STRING,
  event_date STRING,
  status STRING NOT NULL,
  metadata_json STRING,
  updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP()
)
CLUSTER BY pack_id, case_id
OPTIONS (
  description = 'Structured ledger records queried by ADK adjudication tools for cross-checking packet claims'
);

-- 3. Multimodal Packet Adjudication Run Telemetry & Cost Accounting
CREATE TABLE IF NOT EXISTS `{{PROJECT_ID}}.{{DATASET_ID}}.adjudication_runs` (
  run_id STRING NOT NULL,
  pack_id STRING NOT NULL,
  case_id STRING NOT NULL,
  engine_id STRING NOT NULL,
  synthesis_model STRING NOT NULL,
  decision_state STRING NOT NULL,
  confidence_score FLOAT64,
  amount_usd FLOAT64,
  criteria_met_count INT64,
  criteria_not_met_count INT64,
  criteria_missing_count INT64,
  criteria_contradiction_count INT64,
  bbox_source STRING,
  bbox_citation_count INT64,
  policy_citation_precision FLOAT64,
  dlp_findings_count INT64,
  hidden_injection_detected BOOL,
  auto_denial_blocked BOOL,
  latency_ms INT64,
  engine_cost_usd FLOAT64,
  recorded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP()
)
PARTITION BY DATE(recorded_at)
CLUSTER BY pack_id, decision_state
OPTIONS (
  description = 'Adjudication accuracy, safety gate triggers, bbox provenance, latency, and FinOps cost telemetry'
);

-- 4. Active-Learning Golden Corrections (Human-Approved SFT Training Examples)
CREATE TABLE IF NOT EXISTS `{{PROJECT_ID}}.{{DATASET_ID}}.golden_corrections` (
  correction_id STRING NOT NULL,
  pack_id STRING NOT NULL,
  case_id STRING NOT NULL,
  decision_id STRING NOT NULL,
  original_state STRING NOT NULL,
  corrected_state STRING NOT NULL,
  corrected_fields_json STRING NOT NULL,
  reviewer_notes STRING,
  payload_sha256 STRING NOT NULL,
  approved_by STRING NOT NULL,
  exported_to_gcs_uri STRING,
  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP()
)
PARTITION BY DATE(created_at)
CLUSTER BY pack_id, case_id
OPTIONS (
  description = 'Human-approved reviewer corrections exported to GCS JSONL for Vertex AI Supervised Fine-Tuning (SFT)'
);

-- 5. Vertex AI Supervised Fine-Tuning (SFT) Job Registry & Evaluation Curve
CREATE TABLE IF NOT EXISTS `{{PROJECT_ID}}.{{DATASET_ID}}.sft_jobs` (
  job_id STRING NOT NULL,
  pack_id STRING NOT NULL,
  base_model STRING NOT NULL,
  gcs_jsonl_uri STRING NOT NULL,
  example_count INT64 NOT NULL,
  state STRING NOT NULL,
  vertex_job_resource STRING,
  baseline_accuracy FLOAT64,
  tuned_accuracy FLOAT64,
  baseline_cost_per_1k_usd FLOAT64,
  tuned_cost_per_1k_usd FLOAT64,
  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP()
)
PARTITION BY DATE(created_at)
CLUSTER BY pack_id, state
OPTIONS (
  description = 'Vertex AI SFT job tracking and Accuracy vs. Cost/1k docs distillation metrics'
);
