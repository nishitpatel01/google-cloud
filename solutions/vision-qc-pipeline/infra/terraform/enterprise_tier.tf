# Optional Tier-2 Enterprise upgrade resources.
# - `enable_dataflow_tier2` (defaults to `enable_enterprise_scale`): enables the Dataflow API
#   (`dataflow.googleapis.com`), creates the dead-letter Pub/Sub topic (`str10-vision-qc-dlq`),
#   creates a pull subscription (`str10-vision-qc-events-sub`) wired to the DLQ for the decoupled
#   Apache Beam / Dataflow Flex Template in `dataflow_pipeline/`, and grants least-privilege
#   worker IAM bindings.
# - `enable_enterprise_scale = true`: adds a 7-year QC & CAPA compliance archive GCS bucket
#   lifecycle (Nearline -> Coldline -> Delete) and optional Cloud IAP allowlist bindings.

resource "google_project_service" "dataflow" {
  count              = local.dataflow_enabled ? 1 : 0
  project            = var.project_id
  service            = "dataflow.googleapis.com"
  disable_on_destroy = false
}

resource "google_pubsub_topic" "qc_dlq" {
  count      = local.dataflow_enabled ? 1 : 0
  name       = "str10-vision-qc-dlq"
  labels     = local.common_labels
  depends_on = [google_project_service.apis]
}

resource "google_pubsub_subscription" "qc_events_sub" {
  count                = local.dataflow_enabled ? 1 : 0
  name                 = "str10-vision-qc-events-sub"
  topic                = google_pubsub_topic.qc_events.id
  ack_deadline_seconds = 60
  labels               = local.common_labels

  dead_letter_policy {
    dead_letter_topic     = google_pubsub_topic.qc_dlq[0].id
    max_delivery_attempts = 5
  }

  depends_on = [google_pubsub_topic.qc_dlq]
}

resource "google_service_account" "dataflow_worker" {
  count        = local.dataflow_enabled ? 1 : 0
  account_id   = "str10-dataflow-worker"
  display_name = "STR-10 Vision QC Dataflow Worker"
}

resource "google_project_iam_member" "dataflow_worker_roles" {
  for_each = local.dataflow_enabled ? toset([
    "roles/dataflow.worker",
    "roles/pubsub.subscriber",
    "roles/pubsub.publisher",
    "roles/bigquery.jobUser",
  ]) : toset([])
  project    = var.project_id
  role       = each.value
  member     = "serviceAccount:${google_service_account.dataflow_worker[0].email}"
  depends_on = [google_project_service.dataflow]
}

resource "google_storage_bucket_iam_member" "dataflow_worker_gcs" {
  count  = local.dataflow_enabled ? 1 : 0
  bucket = google_storage_bucket.qc_assets.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.dataflow_worker[0].email}"
}

resource "google_bigquery_dataset_iam_member" "dataflow_worker_bq" {
  count      = local.dataflow_enabled ? 1 : 0
  dataset_id = google_bigquery_dataset.qc.dataset_id
  role       = "roles/bigquery.dataEditor"
  member     = "serviceAccount:${google_service_account.dataflow_worker[0].email}"
}

resource "google_storage_bucket" "qc_archive" {
  count                       = var.enable_enterprise_scale ? 1 : 0
  name                        = substr("${local.safe_project}-str10-qc-archive", 0, 63)
  location                    = var.bq_location
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  labels                      = local.common_labels

  versioning {
    enabled = true
  }

  lifecycle_rule {
    condition {
      age = 365
    }
    action {
      type          = "SetStorageClass"
      storage_class = "NEARLINE"
    }
  }

  lifecycle_rule {
    condition {
      age = 730
    }
    action {
      type          = "SetStorageClass"
      storage_class = "COLDLINE"
    }
  }

  lifecycle_rule {
    condition {
      age = 2555 # 7-year FAA/OSHA/FDA/FHWA QC & CAPA compliance archive window
    }
    action {
      type = "Delete"
    }
  }

  depends_on = [google_project_service.apis]
}

resource "google_storage_bucket_iam_member" "runtime_archive_creator" {
  count  = var.enable_enterprise_scale ? 1 : 0
  bucket = google_storage_bucket.qc_archive[0].name
  role   = "roles/storage.objectCreator"
  member = "serviceAccount:${google_service_account.runtime.email}"
}

resource "google_iap_web_cloud_run_service_iam_member" "live_iap_access" {
  for_each               = var.enable_enterprise_scale ? toset(var.iap_members) : toset([])
  project                = var.project_id
  location               = var.region
  cloud_run_service_name = google_cloud_run_v2_service.live_ui.name
  role                   = "roles/iap.httpsResourceAccessor"
  member                 = each.value
}
