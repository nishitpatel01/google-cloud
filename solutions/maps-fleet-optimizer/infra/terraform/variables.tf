variable "project_id" {
  description = "Target Google Cloud project ID."
  type        = string
}

variable "region" {
  description = "Primary Google Cloud region for Cloud Run, Firestore, Model Armor, and Artifact Registry."
  type        = string
  default     = "us-central1"
}

variable "bq_location" {
  description = "BigQuery dataset and GCS bucket multi-region location."
  type        = string
  default     = "US"
}

variable "env" {
  description = "Deployment environment label (dev, demo, staging, prod)."
  type        = string
  default     = "demo"
}

variable "image_uri" {
  description = "Container image URI in Artifact Registry (e.g., us-central1-docker.pkg.dev/PROJECT/str07-maps-fleet-optimizer/maps-fleet-optimizer:v0.6.0)."
  type        = string
}

variable "ingress" {
  description = "Cloud Run v2 ingress setting (INGRESS_TRAFFIC_ALL or INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER for Org Policy v2 / ALB deployments)."
  type        = string
  default     = "INGRESS_TRAFFIC_ALL"
}

variable "enable_enterprise_scale" {
  description = "Tier-2 Enterprise upgrade toggle (warm min_instances=1, higher CPU/memory, Cloud Route Optimization API, 7-year dispatch archive bucket lifecycle, optional Cloud IAP bindings)."
  type        = bool
  default     = false
}

variable "enable_route_optimization_tier2" {
  description = "Explicitly enable routeoptimization.googleapis.com and set ENABLE_ROUTE_OPTIMIZATION_TIER2=true on the Live Cloud Run service (defaults to matching enable_enterprise_scale)."
  type        = bool
  default     = null
}

variable "deploy_replay_service" {
  description = "Deploy companion zero-credential Replay Cloud Run service with role-less service account."
  type        = bool
  default     = true
}

variable "model_armor_template_id" {
  description = "Google Cloud Model Armor template ID."
  type        = string
  default     = "str07-maps-fleet-optimizer-guardrail"
}

variable "maps_api_key_secret_name" {
  description = "Optional Secret Manager secret resource name holding a Google Maps Platform API key (leave empty to use OAuth2 ADC + X-Goog-User-Project)."
  type        = string
  default     = ""
}

variable "iap_members" {
  description = "Optional list of IAM members granted roles/iap.httpsResourceAccessor when enable_enterprise_scale=true (e.g., ['user:dispatcher@example.com'])."
  type        = list(string)
  default     = []
}
