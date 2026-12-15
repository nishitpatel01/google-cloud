# Optional Tier-2 Enterprise upgrade resources (enabled only when enable_enterprise_scale = true).
# Adds 7-year OSHA/EPA EHS audit archive bucket lifecycle (Nearline -> Coldline -> Delete) and optional Cloud IAP allowlist.

resource "google_storage_bucket" "ehs_archive" {
  count                       = var.enable_enterprise_scale ? 1 : 0
  name                        = substr("${local.safe_project}-str06-ehs-archive", 0, 63)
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
      age = 2555 # 7-year OSHA/EPA compliance archive window
    }
    action {
      type = "Delete"
    }
  }

  depends_on = [google_project_service.apis]
}

resource "google_storage_bucket_iam_member" "runtime_archive_creator" {
  count  = var.enable_enterprise_scale ? 1 : 0
  bucket = google_storage_bucket.ehs_archive[0].name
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
