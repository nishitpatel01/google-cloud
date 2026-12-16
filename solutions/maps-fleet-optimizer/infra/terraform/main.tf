locals {
  tier                        = var.enable_enterprise_scale ? "tier2_enterprise" : "tier1_serverless"
  route_optimization_enabled  = coalesce(var.enable_route_optimization_tier2, var.enable_enterprise_scale)

  common_labels = {
    portfolio   = "gcp_ai_accelerators"
    solution_id = "str07"
    solution    = "maps_fleet_optimizer"
    tier        = local.tier
    managed_by  = "terraform"
    env         = var.env
  }

  required_apis = toset([
    "run.googleapis.com",
    "aiplatform.googleapis.com",
    "places.googleapis.com",
    "routes.googleapis.com",
    "bigquery.googleapis.com",
    "storage.googleapis.com",
    "firestore.googleapis.com",
    "dlp.googleapis.com",
    "modelarmor.googleapis.com",
    "artifactregistry.googleapis.com",
    "cloudbuild.googleapis.com",
    "cloudasset.googleapis.com",
    "iap.googleapis.com",
  ])

  runtime_roles = toset([
    "roles/aiplatform.user",
    "roles/serviceusage.serviceUsageConsumer",
    "roles/bigquery.jobUser",
    "roles/datastore.user",
    "roles/dlp.user",
    "roles/modelarmor.user",
    "roles/logging.logWriter",
    "roles/cloudtrace.agent",
  ])

  safe_project = trim(replace(lower(var.project_id), "/[^a-z0-9-]+/", "-"), "-")
  bucket_name  = substr("${local.safe_project}-str07-maps-fleet-optimizer", 0, 63)
}

resource "google_project_service" "apis" {
  for_each           = local.required_apis
  project            = var.project_id
  service            = each.value
  disable_on_destroy = false
}

resource "google_artifact_registry_repository" "repo" {
  location      = var.region
  repository_id = "str07-maps-fleet-optimizer"
  description   = "STR-07 Grounded Fleet, Home-Health & Field-Visit Optimizer container images"
  format        = "DOCKER"
  labels        = local.common_labels
  depends_on    = [google_project_service.apis]
}

resource "google_service_account" "runtime" {
  account_id   = "str07-fleet-run"
  display_name = "STR-07 Maps Fleet Optimizer Runtime"
}

resource "google_service_account" "replay" {
  count        = var.deploy_replay_service ? 1 : 0
  account_id   = "str07-fleet-replay"
  display_name = "STR-07 Maps Fleet Optimizer Replay (Role-less)"
}

resource "google_project_iam_member" "runtime_roles" {
  for_each = local.runtime_roles
  project  = var.project_id
  role     = each.value
  member   = "serviceAccount:${google_service_account.runtime.email}"
}

resource "google_storage_bucket" "fleet_assets" {
  name                        = local.bucket_name
  location                    = var.bq_location
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  labels                      = local.common_labels

  soft_delete_policy {
    retention_duration_seconds = 604800
  }

  depends_on = [google_project_service.apis]
}

resource "google_storage_bucket_iam_member" "runtime_gcs" {
  bucket = google_storage_bucket.fleet_assets.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.runtime.email}"
}

resource "google_bigquery_dataset" "fleet" {
  dataset_id  = "str07_maps_fleet_optimizer"
  location    = var.bq_location
  description = "STR-07 FMCSA/CMS/FDA policy embeddings, dispatch runs, fleet telemetry & manifests"
  labels      = local.common_labels
  depends_on  = [google_project_service.apis]
}

resource "google_bigquery_dataset_iam_member" "runtime_bq_writer" {
  dataset_id = google_bigquery_dataset.fleet.dataset_id
  role       = "roles/bigquery.dataEditor"
  member     = "serviceAccount:${google_service_account.runtime.email}"
}

resource "google_firestore_database" "fleet" {
  name        = "str07-maps-fleet-optimizer"
  location_id = var.region
  type        = "FIRESTORE_NATIVE"
  depends_on  = [google_project_service.apis]
}

resource "google_cloud_run_v2_service" "live_ui" {
  name       = "str07-fleet-ui"
  location   = var.region
  ingress    = var.ingress
  labels     = local.common_labels
  depends_on = [google_project_service.apis]

  template {
    service_account = google_service_account.runtime.email
    timeout         = "600s"

    scaling {
      min_instance_count = var.enable_enterprise_scale ? 1 : 0
      max_instance_count = var.enable_enterprise_scale ? 6 : 2
    }

    containers {
      image = var.image_uri
      ports {
        container_port = 8080
      }
      resources {
        limits = {
          cpu    = var.enable_enterprise_scale ? "2" : "1"
          memory = var.enable_enterprise_scale ? "4Gi" : "2Gi"
        }
      }
      env {
        name  = "GCP_PROJECT_ID"
        value = var.project_id
      }
      env {
        name  = "GCP_REGION"
        value = var.region
      }
      env {
        name  = "GOOGLE_GENAI_USE_VERTEXAI"
        value = "TRUE"
      }
      env {
        name  = "GOOGLE_CLOUD_PROJECT"
        value = var.project_id
      }
      env {
        name  = "GOOGLE_CLOUD_LOCATION"
        value = "global"
      }
      env {
        name  = "GCP_ENV"
        value = var.env
      }
      env {
        name  = "GCP_TIER"
        value = local.tier
      }
      env {
        name  = "BQ_DATASET"
        value = google_bigquery_dataset.fleet.dataset_id
      }
      env {
        name  = "BQ_LOCATION"
        value = var.bq_location
      }
      env {
        name  = "GCS_BUCKET"
        value = google_storage_bucket.fleet_assets.name
      }
      env {
        name  = "FIRESTORE_DATABASE"
        value = google_firestore_database.fleet.name
      }
      env {
        name  = "MODEL_ARMOR_LOCATION"
        value = var.region
      }
      env {
        name  = "MODEL_ARMOR_TEMPLATE_ID"
        value = var.model_armor_template_id
      }
      env {
        name  = "MAPS_API_KEY_SECRET_NAME"
        value = var.maps_api_key_secret_name
      }
      env {
        name  = "ENABLE_ROUTE_OPTIMIZATION_TIER2"
        value = local.route_optimization_enabled ? "true" : "false"
      }
      env {
        name  = "DEMO_MODE"
        value = "live"
      }
    }
  }
}

resource "google_cloud_run_v2_service" "replay_ui" {
  count      = var.deploy_replay_service ? 1 : 0
  name       = "str07-fleet-replay"
  location   = var.region
  ingress    = var.ingress
  labels     = local.common_labels
  depends_on = [google_project_service.apis]

  template {
    service_account = google_service_account.replay[0].email
    timeout         = "600s"

    scaling {
      min_instance_count = 0
      max_instance_count = 3
    }

    containers {
      image = var.image_uri
      ports {
        container_port = 8080
      }
      resources {
        limits = {
          cpu    = "1"
          memory = "1Gi"
        }
      }
      env {
        name  = "GCP_ENV"
        value = var.env
      }
      env {
        name  = "DEMO_MODE"
        value = "replay"
      }
    }
  }
}
