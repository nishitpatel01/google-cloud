locals {
  tier1_apis = toset([
    "run.googleapis.com",
    "aiplatform.googleapis.com",
    "bigquery.googleapis.com",
    "bigqueryconnection.googleapis.com",
    "biglake.googleapis.com",
    "storage.googleapis.com",
    "firestore.googleapis.com",
    "workflows.googleapis.com",
    "workflowexecutions.googleapis.com",
    "dlp.googleapis.com",
    "modelarmor.googleapis.com",
    "artifactregistry.googleapis.com",
    "cloudbuild.googleapis.com",
    "cloudasset.googleapis.com",
    "iap.googleapis.com",
  ])

  tier2_apis = var.enable_enterprise_scale ? toset([
    "dataplex.googleapis.com",
    "vpcaccess.googleapis.com",
  ]) : toset([])
}

resource "google_project_service" "tier1" {
  for_each           = local.tier1_apis
  project            = var.project_id
  service            = each.value
  disable_on_destroy = false
}

resource "google_project_service" "tier2" {
  for_each           = local.tier2_apis
  project            = var.project_id
  service            = each.value
  disable_on_destroy = false
}
