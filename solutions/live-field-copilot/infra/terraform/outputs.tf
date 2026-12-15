output "live_service_url" {
  description = "Live Cloud Run service URL (STR-06 Live Field Copilot)."
  value       = google_cloud_run_v2_service.live_ui.uri
}

output "replay_service_url" {
  description = "Zero-credential Replay Cloud Run service URL (when enabled)."
  value       = var.deploy_replay_service ? google_cloud_run_v2_service.replay_ui[0].uri : ""
}

output "bigquery_dataset_id" {
  value = google_bigquery_dataset.copilot.dataset_id
}

output "gcs_bucket_name" {
  value = google_storage_bucket.field_assets.name
}

output "firestore_database_name" {
  value = google_firestore_database.copilot.name
}

output "runtime_service_account_email" {
  value = google_service_account.runtime.email
}

output "tier2_ehs_archive_bucket" {
  description = "Optional Tier-2 7-year EHS archive bucket name (empty on Tier-1 Serverless)."
  value       = var.enable_enterprise_scale ? google_storage_bucket.ehs_archive[0].name : ""
}
