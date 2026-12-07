-- ACC-02 BigQuery ML Champion / Challenger Churn Classifier & Shapley Explainability
-- FAIRNESS-BY-DESIGN INVARIANT: Protected attributes (gender, senior_citizen) are strictly
-- excluded from the CREATE MODEL feature SELECT list and retained solely for post-hoc equity checks.

-- 1. Train & Register BQML Boosted Tree Classifier to Vertex AI Model Registry
CREATE OR REPLACE MODEL `{project_id}.{dataset_id}.{model_name}`
OPTIONS (
  model_type = 'BOOSTED_TREE_CLASSIFIER',
  input_label_cols = ['churned'],
  auto_class_weights = TRUE,
  enable_global_explain = TRUE,
  max_iterations = 25,
  data_split_method = 'CUSTOM',
  data_split_col = 'is_eval_split',
  model_registry = 'vertex_ai',
  vertex_ai_model_id = '{vertex_model_id}',
  labels = [
    ('portfolio', 'gcp_ai_accelerators'),
    ('solution_id', 'acc02'),
    ('solution', 'lakehouse_mlops'),
    ('tier', '{tier}'),
    ('managed_by', '{managed_by}'),
    ('env', '{env}')
  ]
) AS
SELECT
  contract_type,
  tenure_months,
  monthly_charges_usd,
  total_charges_usd,
  internet_service,
  online_security,
  online_backup,
  device_protection,
  tech_support,
  streaming_tv,
  streaming_movies,
  payment_method,
  paperless_billing,
  partner,
  dependents,
  phone_service,
  multiple_lines,
  churned,
  (split_bucket = 'eval') AS is_eval_split
FROM `{project_id}.{dataset_id}.churn_customers`;

-- 2. Evaluate Model ROC-AUC and Log Loss
-- SELECT roc_auc, log_loss, accuracy, precision, recall, f1_score
-- FROM ML.EVALUATE(MODEL `{project_id}.{dataset_id}.{model_name}`);

-- 3. Per-Account Shapley Attribution Explanations
-- SELECT *
-- FROM ML.EXPLAIN_PREDICT(
--   MODEL `{project_id}.{dataset_id}.{model_name}`,
--   (
--     SELECT
--       customer_id, contract_type, tenure_months, monthly_charges_usd, total_charges_usd,
--       internet_service, online_security, online_backup, device_protection, tech_support,
--       streaming_tv, streaming_movies, payment_method, paperless_billing, partner,
--       dependents, phone_service, multiple_lines
--     FROM `{project_id}.{dataset_id}.churn_customers`
--     WHERE split_bucket = 'eval'
--     LIMIT 25
--   ),
--   STRUCT(5 AS top_k_features)
-- );
