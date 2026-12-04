# Artifact Registry repository for ACC-04 container images
resource "google_artifact_registry_repository" "images" {
  location      = var.region
  repository_id = local.artifact_repo_id
  description   = "ACC-04 Operations & Incident War Room container images"
  format        = "DOCKER"
  labels        = local.common_labels

  depends_on = [google_project_service.tier1]
}

# BigQuery dataset for operational telemetry, public intel, runbooks, and remediation audit trail
resource "google_bigquery_dataset" "warroom" {
  dataset_id                  = var.bq_dataset
  friendly_name               = "ACC-04 Operations & Incident War Room"
  description                 = "Operational telemetry, public threat/domain intel, runbooks, and immutable saga audit trail"
  location                    = var.bq_location
  delete_contents_on_destroy  = false
  labels                      = local.common_labels

  depends_on = [google_project_service.tier1]
}

# Dataset-scoped BigQuery WRITER grant (never project-wide BigQuery dataEditor)
resource "google_bigquery_dataset_iam_member" "runtime_dataset_editor" {
  dataset_id = google_bigquery_dataset.warroom.dataset_id
  role       = "roles/bigquery.dataEditor"
  member     = "serviceAccount:${google_service_account.runtime.email}"
}

# Dedicated named Firestore Native database for two-click approval & idempotency ledger
# Avoids colliding with projects whose (default) DB is DATASTORE_MODE
resource "google_firestore_database" "warroom" {
  project                     = var.project_id
  name                        = var.firestore_database
  location_id                 = var.region
  type                        = "FIRESTORE_NATIVE"
  concurrency_mode            = "OPTIMISTIC"
  delete_protection_state     = "DELETE_PROTECTION_DISABLED"
  deletion_policy             = "DELETE"

  depends_on = [google_project_service.tier1]
}

# Atomic Google Cloud Workflows Sagas (with try/except automatic compensation rollback)
resource "google_workflows_workflow" "o2c_saga" {
  name            = local.workflow_o2c
  region          = var.region
  description     = "ACC-04 Supply Chain O2C atomic reroute saga with WMS compensation rollback"
  service_account = google_service_account.runtime.id
  source_contents = file("${path.module}/../workflows/o2c_saga.yaml")
  labels          = local.common_labels

  depends_on = [google_project_service.tier1, google_project_iam_member.runtime_roles]
}

resource "google_workflows_workflow" "secops_contain" {
  name            = local.workflow_secops
  region          = var.region
  description     = "ACC-04 SecOps IAM containment saga with compensating rollback"
  service_account = google_service_account.runtime.id
  source_contents = file("${path.module}/../workflows/secops_contain.yaml")
  labels          = local.common_labels

  depends_on = [google_project_service.tier1, google_project_iam_member.runtime_roles]
}

resource "google_workflows_workflow" "sre_rollback" {
  name            = local.workflow_sre
  region          = var.region
  description     = "ACC-04 Cloud SRE traffic rollback & circuit-breaker saga with compensating rollback"
  service_account = google_service_account.runtime.id
  source_contents = file("${path.module}/../workflows/sre_rollback.yaml")
  labels          = local.common_labels

  depends_on = [google_project_service.tier1, google_project_iam_member.runtime_roles]
}
