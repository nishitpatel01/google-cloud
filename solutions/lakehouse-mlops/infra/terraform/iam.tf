# Dedicated least-privilege runtime service account (zero JSON keys)
resource "google_service_account" "runtime" {
  account_id   = local.runtime_sa_id
  display_name = "ACC-02 Lakehouse & MLOps Runtime"
  description  = "Least-privilege runtime SA for ACC-02 Cloud Run, BigQuery/BigLake, BQML, Firestore, Workflows, DLP, and Vertex AI"
}

locals {
  runtime_project_roles = toset([
    "roles/aiplatform.user",
    "roles/bigquery.jobUser",
    "roles/bigquery.connectionUser",
    "roles/datastore.user",
    "roles/workflows.invoker",
    "roles/dlp.user",
    "roles/modelarmor.user",
    "roles/logging.logWriter",
    "roles/cloudtrace.agent",
  ])
}

resource "google_project_iam_member" "runtime_roles" {
  for_each = local.runtime_project_roles
  project  = var.project_id
  role     = each.value
  member   = "serviceAccount:${google_service_account.runtime.email}"
}

# Zero-privilege role-less SA for optional Replay service
resource "google_service_account" "replay" {
  count        = var.deploy_replay_service ? 1 : 0
  account_id   = local.replay_sa_id
  display_name = "ACC-02 Lakehouse & MLOps Replay (Role-less)"
  description  = "Zero-privilege service account for Replay-only Cloud Run service"
}
