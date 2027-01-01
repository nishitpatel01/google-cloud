output "live_service_url" {
  description = "Live Cloud Run service URL (STR-10 Vision QC Pipeline)."
  value       = google_cloud_run_v2_service.live_ui.uri
}

output "replay_service_url" {
  description = "Zero-credential Replay Cloud Run service URL (when enabled)."
  value       = var.deploy_replay_service ? google_cloud_run_v2_service.replay_ui[0].uri : ""
}

output "bigquery_dataset_id" {
  value = google_bigquery_dataset.qc.dataset_id
}

output "gcs_bucket_name" {
  value = google_storage_bucket.qc_assets.name
}

output "firestore_database_name" {
  value = google_firestore_database.qc.name
}

output "pubsub_topic_name" {
  value = google_pubsub_topic.qc_events.name
}

output "runtime_service_account_email" {
  value = google_service_account.runtime.email
}

output "dataflow_tier2_enabled" {
  description = "Whether the Dataflow Flex Template API & DLQ resources (Tier-2) are enabled."
  value       = local.dataflow_enabled
}

output "tier2_dlq_topic_name" {
  description = "Optional Tier-2 Pub/Sub dead-letter topic name (empty when Dataflow Tier-2 is disabled)."
  value       = local.dataflow_enabled ? google_pubsub_topic.qc_dlq[0].name : ""
}

output "tier2_qc_archive_bucket" {
  description = "Optional Tier-2 7-year QC & CAPA compliance archive bucket name (empty on Tier-1 Serverless)."
  value       = var.enable_enterprise_scale ? google_storage_bucket.qc_archive[0].name : ""
}
