output "live_service_url" {
  description = "Live Cloud Run service URL (ACC-03 Support Agent Assist)."
  value       = google_cloud_run_v2_service.live_ui.uri
}

output "replay_service_url" {
  description = "Zero-credential Replay Cloud Run service URL (when enabled)."
  value       = var.deploy_replay_service ? google_cloud_run_v2_service.replay_ui[0].uri : ""
}

output "bigquery_dataset_id" {
  value = google_bigquery_dataset.support.dataset_id
}

output "gcs_bucket_name" {
  value = google_storage_bucket.kb_assets.name
}

output "firestore_database_name" {
  value = google_firestore_database.support.name
}

output "runtime_service_account_email" {
  value = google_service_account.runtime.email
}
