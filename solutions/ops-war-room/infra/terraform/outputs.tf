output "live_service_url" {
  description = "Live Cloud Run service URL (IAP-protected when access_mode = 'iap')"
  value       = google_cloud_run_v2_service.live.uri
}

output "replay_service_url" {
  description = "Public zero-credential Replay Cloud Run service URL (when enabled)"
  value       = var.deploy_replay_service ? google_cloud_run_v2_service.replay[0].uri : ""
}

output "runtime_service_account" {
  description = "Dedicated least-privilege runtime service account email"
  value       = google_service_account.runtime.email
}

output "bigquery_dataset_id" {
  description = "Provisioned BigQuery dataset ID"
  value       = google_bigquery_dataset.warroom.dataset_id
}

output "firestore_database_name" {
  description = "Provisioned named Firestore Native database ID"
  value       = google_firestore_database.warroom.name
}

output "workflow_names" {
  description = "Provisioned atomic Cloud Workflows saga names"
  value = [
    google_workflows_workflow.o2c_saga.name,
    google_workflows_workflow.secops_contain.name,
    google_workflows_workflow.sre_rollback.name,
  ]
}
