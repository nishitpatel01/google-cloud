# Optional Tier-2 Enterprise upgrade resources (enabled only when enable_enterprise_scale = true).
# Adds Cloud Healthcare API FHIR R4 store for clinical Prior Auth EHR ingestion and optional Cloud IAP allowlist.

resource "google_project_service" "healthcare_api" {
  count              = var.enable_enterprise_scale ? 1 : 0
  project            = var.project_id
  service            = "healthcare.googleapis.com"
  disable_on_destroy = false
}

resource "google_healthcare_dataset" "clinical_packets" {
  count      = var.enable_enterprise_scale ? 1 : 0
  name       = "acc01-packet-adjudicator-clinical"
  location   = var.region
  time_zone  = "UTC"
  depends_on = [google_project_service.healthcare_api]
}

resource "google_healthcare_fhir_store" "prior_auth_r4" {
  count                         = var.enable_enterprise_scale ? 1 : 0
  name                          = "acc01-prior-auth-fhir-r4"
  dataset                       = google_healthcare_dataset.clinical_packets[0].id
  version                       = "R4"
  enable_update_create          = true
  disable_referential_integrity = false
  labels                        = local.common_labels
}

resource "google_healthcare_fhir_store_iam_member" "runtime_fhir_reader" {
  count         = var.enable_enterprise_scale ? 1 : 0
  fhir_store_id = google_healthcare_fhir_store.prior_auth_r4[0].id
  role          = "roles/healthcare.fhirResourceReader"
  member        = "serviceAccount:${google_service_account.runtime.email}"
}

resource "google_iap_web_cloud_run_service_iam_member" "live_iap_access" {
  for_each               = var.enable_enterprise_scale ? toset(var.iap_members) : toset([])
  project                = var.project_id
  location               = var.region
  cloud_run_service_name = google_cloud_run_v2_service.live_ui.name
  role                   = "roles/iap.httpsResourceAccessor"
  member                 = each.value
}
