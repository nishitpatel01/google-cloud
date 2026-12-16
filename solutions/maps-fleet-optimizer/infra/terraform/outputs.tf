output "live_service_url" {
  description = "Live Cloud Run service URL (STR-07 Maps Fleet Optimizer)."
  value       = google_cloud_run_v2_service.live_ui.uri
}

output "replay_service_url" {
  description = "Zero-credential Replay Cloud Run service URL (when enabled)."
  value       = var.deploy_replay_service ? google_cloud_run_v2_service.replay_ui[0].uri : ""
}

output "bigquery_dataset_id" {
  value = google_bigquery_dataset.fleet.dataset_id
}

output "gcs_bucket_name" {
  value = google_storage_bucket.fleet_assets.name
}

output "firestore_database_name" {
  value = google_firestore_database.fleet.name
}

output "runtime_service_account_email" {
  value = google_service_account.runtime.email
}

output "route_optimization_tier2_enabled" {
  description = "Whether Google Cloud Route Optimization API (Tier-2) is enabled."
  value       = local.route_optimization_enabled
}

output "tier2_dispatch_archive_bucket" {
  description = "Optional Tier-2 7-year dispatch compliance archive bucket name (empty on Tier-1 Serverless)."
  value       = var.enable_enterprise_scale ? google_storage_bucket.dispatch_archive[0].name : ""
}
