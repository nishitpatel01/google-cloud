output "live_service_url" {
  description = "Live Cloud Run service URL (IAP-protected when access_mode = 'iap')"
  value       = google_cloud_run_v2_service.live.uri
}

output "replay_service_url" {
  description = "Zero-credential Replay Cloud Run service URL (when enabled)"
  value       = var.deploy_replay_service ? google_cloud_run_v2_service.replay[0].uri : ""
}

output "runtime_service_account" {
  description = "Dedicated least-privilege runtime service account email"
  value       = google_service_account.runtime.email
}

output "gcs_lakehouse_bucket" {
  description = "Provisioned GCS bucket for open BigLake Parquet lakehouse files"
  value       = google_storage_bucket.lakehouse_parquet.name
}

output "biglake_connection_id" {
  description = "Provisioned BigQuery Cloud Resource connection backing BigLake Parquet tables"
  value       = google_bigquery_connection.biglake.name
}

output "bigquery_dataset_id" {
  description = "Provisioned BigQuery dataset ID"
  value       = google_bigquery_dataset.lakehouse.dataset_id
}

output "firestore_database_name" {
  description = "Provisioned named Firestore Native database ID"
  value       = google_firestore_database.lakehouse.name
}

output "workflow_ct_retrain_name" {
  description = "Provisioned fairness-gated CT retrain Cloud Workflow name"
  value       = google_workflows_workflow.ct_retrain.name
}
