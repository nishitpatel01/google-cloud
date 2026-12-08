# Artifact Registry repository for ACC-02 container images
resource "google_artifact_registry_repository" "images" {
  location      = var.region
  repository_id = local.artifact_repo_id
  description   = "ACC-02 Self-Correcting Agentic Lakehouse, BI & MLOps CT container images"
  format        = "DOCKER"
  labels        = local.common_labels

  depends_on = [google_project_service.tier1]
}

# GCS Bucket for open Apache Parquet lakehouse files (BigLake external tables)
resource "google_storage_bucket" "lakehouse_parquet" {
  name                        = local.gcs_bucket_name
  location                    = var.bq_location
  storage_class               = "STANDARD"
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = false
  labels                      = local.common_labels

  depends_on = [google_project_service.tier1]
}

# Bucket-scoped GCS objectAdmin grant for Runtime SA (never project-wide storage admin)
resource "google_storage_bucket_iam_member" "runtime_bucket_objects" {
  bucket = google_storage_bucket.lakehouse_parquet.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.runtime.email}"
}

# BigQuery Cloud Resource Connection for BigLake Apache Parquet federation
resource "google_bigquery_connection" "biglake" {
  connection_id = var.biglake_connection
  location      = var.bq_location
  friendly_name = "ACC-02 BigLake Parquet Connection"
  description   = "Cloud Resource connection backing BigLake external Parquet tables"
  cloud_resource {}

  depends_on = [google_project_service.tier1]
}

# Grant BigLake connection service account read-only access to the Parquet bucket
resource "google_storage_bucket_iam_member" "biglake_sa_reader" {
  bucket = google_storage_bucket.lakehouse_parquet.name
  role   = "roles/storage.objectViewer"
  member = "serviceAccount:${google_bigquery_connection.biglake.cloud_resource[0].service_account_id}"
}

# BigQuery dataset for native tables, BigLake Parquet external tables, and BQML models
resource "google_bigquery_dataset" "lakehouse" {
  dataset_id                 = var.bq_dataset
  friendly_name              = "ACC-02 Agentic Lakehouse & MLOps CT"
  description                = "Curated real public retail, churn, and SEC EDGAR datasets, BigLake Parquet tables, and fairness-by-design BQML models"
  location                   = var.bq_location
  delete_contents_on_destroy = false
  labels                     = local.common_labels

  depends_on = [google_project_service.tier1]
}

# Dataset-scoped BigQuery dataEditor grant for runtime SA (never project-wide dataEditor)
resource "google_bigquery_dataset_iam_member" "runtime_dataset_editor" {
  dataset_id = google_bigquery_dataset.lakehouse.dataset_id
  role       = "roles/bigquery.dataEditor"
  member     = "serviceAccount:${google_service_account.runtime.email}"
}

# Dedicated named Firestore Native database for drift state & two-click CT promotion ledger
resource "google_firestore_database" "lakehouse" {
  project                 = var.project_id
  name                    = var.firestore_database
  location_id             = var.region
  type                    = "FIRESTORE_NATIVE"
  concurrency_mode        = "OPTIMISTIC"
  delete_protection_state = "DELETE_PROTECTION_DISABLED"
  deletion_policy         = "DELETE"

  depends_on = [google_project_service.tier1]
}

# Automated Continuous Training (CT) Champion vs. Challenger Cloud Workflow
resource "google_workflows_workflow" "ct_retrain" {
  name            = local.workflow_ct_retrain
  region          = var.region
  description     = "ACC-02 fairness-gated BQML Champion vs. Challenger Continuous Training workflow"
  service_account = google_service_account.runtime.id
  source_contents = file("${path.module}/../workflows/acc02-ct-retrain.yaml")
  labels          = local.common_labels

  depends_on = [google_project_service.tier1, google_project_iam_member.runtime_roles]
}
