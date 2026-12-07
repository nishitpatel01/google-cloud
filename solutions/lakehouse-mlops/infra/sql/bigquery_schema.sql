-- ACC-02 Self-Correcting Agentic Lakehouse, BI & MLOps CT
-- BigQuery Native + BigLake Apache Parquet Schema DDL
-- Parameter placeholders: {project_id}, {dataset_id}, {gcs_bucket}, {biglake_connection}, {env}, {tier}, {managed_by}

CREATE SCHEMA IF NOT EXISTS `{project_id}.{dataset_id}`
OPTIONS (
  location = 'US',
  description = 'ACC-02 Agentic Lakehouse, BI & MLOps CT analytical store and BigLake catalog',
  labels = [
    ('portfolio', 'gcp_ai_accelerators'),
    ('solution_id', 'acc02'),
    ('solution', 'lakehouse_mlops'),
    ('tier', '{tier}'),
    ('managed_by', '{managed_by}'),
    ('env', '{env}')
  ]
);

-- ============================================================================
-- Pack 1: Retail Margin & SKU Demand (Real bigquery-public-data.thelook_ecommerce)
-- ============================================================================

CREATE TABLE IF NOT EXISTS `{project_id}.{dataset_id}.retail_distribution_centers` (
  center_id INT64 NOT NULL,
  center_name STRING NOT NULL,
  region STRING NOT NULL,
  latitude FLOAT64,
  longitude FLOAT64,
  data_origin STRING NOT NULL
)
OPTIONS (
  labels = [
    ('portfolio', 'gcp_ai_accelerators'),
    ('solution_id', 'acc02'),
    ('solution', 'lakehouse_mlops'),
    ('tier', '{tier}'),
    ('managed_by', '{managed_by}'),
    ('env', '{env}')
  ]
);

CREATE TABLE IF NOT EXISTS `{project_id}.{dataset_id}.retail_products` (
  product_id INT64 NOT NULL,
  sku STRING NOT NULL,
  product_name STRING,
  category STRING NOT NULL,
  brand STRING NOT NULL,
  department STRING NOT NULL,
  unit_cost_usd FLOAT64 NOT NULL,
  retail_price_usd FLOAT64 NOT NULL,
  center_id INT64 NOT NULL,
  data_origin STRING NOT NULL
)
CLUSTER BY category, brand
OPTIONS (
  labels = [
    ('portfolio', 'gcp_ai_accelerators'),
    ('solution_id', 'acc02'),
    ('solution', 'lakehouse_mlops'),
    ('tier', '{tier}'),
    ('managed_by', '{managed_by}'),
    ('env', '{env}')
  ]
);

CREATE TABLE IF NOT EXISTS `{project_id}.{dataset_id}.retail_order_items` (
  order_item_id INT64 NOT NULL,
  order_id INT64 NOT NULL,
  product_id INT64 NOT NULL,
  center_id INT64 NOT NULL,
  order_date DATE NOT NULL,
  order_status STRING NOT NULL,
  category STRING NOT NULL,
  brand STRING NOT NULL,
  region STRING NOT NULL,
  sale_price_usd FLOAT64 NOT NULL,
  retail_price_usd FLOAT64 NOT NULL,
  unit_cost_usd FLOAT64 NOT NULL,
  promo_discount_usd FLOAT64 NOT NULL,
  gross_margin_usd FLOAT64 NOT NULL,
  data_origin STRING NOT NULL
)
PARTITION BY order_date
CLUSTER BY region, category
OPTIONS (
  labels = [
    ('portfolio', 'gcp_ai_accelerators'),
    ('solution_id', 'acc02'),
    ('solution', 'lakehouse_mlops'),
    ('tier', '{tier}'),
    ('managed_by', '{managed_by}'),
    ('env', '{env}')
  ]
);

CREATE TABLE IF NOT EXISTS `{project_id}.{dataset_id}.retail_weekly_kpis` (
  week_start DATE NOT NULL,
  region STRING NOT NULL,
  category STRING NOT NULL,
  order_count INT64 NOT NULL,
  unit_count INT64 NOT NULL,
  revenue_usd FLOAT64 NOT NULL,
  cogs_usd FLOAT64 NOT NULL,
  gross_margin_usd FLOAT64 NOT NULL,
  gross_margin_pct FLOAT64 NOT NULL,
  promo_discount_usd FLOAT64 NOT NULL,
  return_rate_pct FLOAT64 NOT NULL,
  data_origin STRING NOT NULL
)
PARTITION BY week_start
CLUSTER BY region, category
OPTIONS (
  labels = [
    ('portfolio', 'gcp_ai_accelerators'),
    ('solution_id', 'acc02'),
    ('solution', 'lakehouse_mlops'),
    ('tier', '{tier}'),
    ('managed_by', '{managed_by}'),
    ('env', '{env}')
  ]
);

-- BigLake External Parquet Table (open-format GCS federation without ETL duplication)
CREATE OR REPLACE EXTERNAL TABLE `{project_id}.{dataset_id}.retail_pos_biglake`
WITH CONNECTION `{project_id}.US.{biglake_connection}`
OPTIONS (
  format = 'PARQUET',
  uris = ['gs://{gcs_bucket}/parquet/retail_margin_demand/retail_order_items.parquet']
);

-- ============================================================================
-- Pack 2: SaaS / Telco Churn Shapley & Automated CT (Real IBM Telco Churn, Apache 2.0)
-- ============================================================================

CREATE TABLE IF NOT EXISTS `{project_id}.{dataset_id}.churn_customers` (
  customer_id STRING NOT NULL,
  -- Protected demographic attributes retained strictly for post-hoc fairness audits (EXCLUDED from training)
  gender STRING NOT NULL,
  senior_citizen INT64 NOT NULL,
  -- Allowed behavioral & commercial model features
  partner STRING NOT NULL,
  dependents STRING NOT NULL,
  tenure_months INT64 NOT NULL,
  phone_service STRING NOT NULL,
  multiple_lines STRING NOT NULL,
  internet_service STRING NOT NULL,
  online_security STRING NOT NULL,
  online_backup STRING NOT NULL,
  device_protection STRING NOT NULL,
  tech_support STRING NOT NULL,
  streaming_tv STRING NOT NULL,
  streaming_movies STRING NOT NULL,
  contract_type STRING NOT NULL,
  paperless_billing STRING NOT NULL,
  payment_method STRING NOT NULL,
  monthly_charges_usd FLOAT64 NOT NULL,
  total_charges_usd FLOAT64 NOT NULL,
  annual_arr_usd FLOAT64 NOT NULL,
  churned INT64 NOT NULL,
  split_bucket STRING NOT NULL,
  data_origin STRING NOT NULL
)
CLUSTER BY contract_type, internet_service
OPTIONS (
  labels = [
    ('portfolio', 'gcp_ai_accelerators'),
    ('solution_id', 'acc02'),
    ('solution', 'lakehouse_mlops'),
    ('tier', '{tier}'),
    ('managed_by', '{managed_by}'),
    ('env', '{env}')
  ]
);

CREATE TABLE IF NOT EXISTS `{project_id}.{dataset_id}.ct_model_audit` (
  ct_run_id STRING NOT NULL,
  recorded_at TIMESTAMP NOT NULL,
  champion_model STRING NOT NULL,
  challenger_model STRING NOT NULL,
  drift_psi FLOAT64 NOT NULL,
  champion_roc_auc FLOAT64 NOT NULL,
  challenger_roc_auc FLOAT64 NOT NULL,
  max_fpr_gap FLOAT64 NOT NULL,
  max_tpr_gap FLOAT64 NOT NULL,
  gate_passed BOOL NOT NULL,
  final_state STRING NOT NULL,
  challenger_sha256 STRING NOT NULL,
  approved_by STRING
)
PARTITION BY DATE(recorded_at)
OPTIONS (
  labels = [
    ('portfolio', 'gcp_ai_accelerators'),
    ('solution_id', 'acc02'),
    ('solution', 'lakehouse_mlops'),
    ('tier', '{tier}'),
    ('managed_by', '{managed_by}'),
    ('env', '{env}')
  ]
);

-- ============================================================================
-- Pack 3: CFO P&L Variance & Open BigLake Parquet (Real SEC EDGAR XBRL, US Gov Public Domain)
-- ============================================================================

CREATE TABLE IF NOT EXISTS `{project_id}.{dataset_id}.cfo_quarterly_variance` (
  filing_key STRING NOT NULL,
  cik STRING NOT NULL,
  ticker STRING NOT NULL,
  company_name STRING NOT NULL,
  sector STRING NOT NULL,
  fiscal_year INT64 NOT NULL,
  fiscal_quarter STRING NOT NULL,
  period_end DATE NOT NULL,
  revenue_usd_m FLOAT64 NOT NULL,
  cogs_usd_m FLOAT64 NOT NULL,
  gross_profit_usd_m FLOAT64 NOT NULL,
  operating_expense_usd_m FLOAT64 NOT NULL,
  operating_income_usd_m FLOAT64 NOT NULL,
  gross_margin_pct FLOAT64 NOT NULL,
  operating_margin_pct FLOAT64 NOT NULL,
  plan_revenue_usd_m FLOAT64 NOT NULL,
  plan_operating_income_usd_m FLOAT64 NOT NULL,
  revenue_variance_usd_m FLOAT64 NOT NULL,
  operating_income_variance_usd_m FLOAT64 NOT NULL,
  data_origin STRING NOT NULL
)
PARTITION BY period_end
CLUSTER BY sector, ticker
OPTIONS (
  labels = [
    ('portfolio', 'gcp_ai_accelerators'),
    ('solution_id', 'acc02'),
    ('solution', 'lakehouse_mlops'),
    ('tier', '{tier}'),
    ('managed_by', '{managed_by}'),
    ('env', '{env}')
  ]
);

CREATE OR REPLACE EXTERNAL TABLE `{project_id}.{dataset_id}.cfo_edgar_filings_biglake`
WITH CONNECTION `{project_id}.US.{biglake_connection}`
OPTIONS (
  format = 'PARQUET',
  uris = ['gs://{gcs_bucket}/parquet/cfo_variance_iceberg/cfo_quarterly_variance.parquet']
);
