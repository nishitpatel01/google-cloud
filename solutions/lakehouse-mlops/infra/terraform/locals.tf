locals {
  solution_id   = "acc02"
  solution_slug = "lakehouse_mlops"
  portfolio_id  = "gcp_ai_accelerators"
  tier_label    = var.enable_enterprise_scale ? "tier2_enterprise" : "tier1_serverless"

  # Mandatory 6-key GCP FinOps & Discovery Label Standard applied across every resource
  common_labels = {
    portfolio   = local.portfolio_id
    solution_id = local.solution_id
    solution    = local.solution_slug
    tier        = local.tier_label
    managed_by  = "terraform"
    env         = var.app_env
  }

  artifact_repo_id    = "acc02-lakehouse-mlops"
  live_service_name   = "acc02-lakehouse-ui"
  replay_service_name = "acc02-lakehouse-replay"
  runtime_sa_id       = "acc02-lakehouse-run"
  replay_sa_id        = "acc02-lakehouse-replay"
  workflow_ct_retrain = "acc02-ct-retrain"
  gcs_bucket_name     = substr("${replace(lower(var.project_id), "/[^a-z0-9-]+/", "-")}-acc02-lakehouse-mlops", 0, 63)
}
