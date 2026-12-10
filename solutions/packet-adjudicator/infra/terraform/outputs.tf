output "live_service_url" {
  description = "Live Cloud Run service URL (ACC-01 Packet Adjudicator)."
  value       = google_cloud_run_v2_service.live_ui.uri
}

output "replay_service_url" {
  description = "Zero-credential Replay Cloud Run service URL (when enabled)."
  value       = var.deploy_replay_service ? google_cloud_run_v2_service.replay_ui[0].uri : ""
}

output "docai_processor_id" {
  description = "Document AI Layout Parser processor ID."
  value       = basename(google_document_ai_processor.layout_parser.id)
}

output "bigquery_dataset_id" {
  value = google_bigquery_dataset.adjudicator.dataset_id
}

output "gcs_bucket_name" {
  value = google_storage_bucket.packet_assets.name
}

output "firestore_database_name" {
  value = google_firestore_database.adjudicator.name
}

output "runtime_service_account_email" {
  value = google_service_account.runtime.email
}

output "tier2_fhir_store_id" {
  description = "Optional Tier-2 Cloud Healthcare FHIR R4 store ID (empty on Tier-1 Serverless)."
  value       = var.enable_enterprise_scale ? google_healthcare_fhir_store.prior_auth_r4[0].id : ""
}
