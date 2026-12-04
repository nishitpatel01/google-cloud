locals {
  solution_id   = "acc04"
  solution_slug = "ops_war_room"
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

  artifact_repo_id    = "acc04-ops-war-room"
  live_service_name   = "acc04-warroom-ui"
  replay_service_name = "acc04-warroom-replay"
  runtime_sa_id       = "acc04-warroom-run"
  replay_sa_id        = "acc04-warroom-replay"
  workflow_o2c        = "acc04-o2c-saga"
  workflow_secops     = "acc04-secops-contain"
  workflow_sre        = "acc04-sre-rollback"
}
