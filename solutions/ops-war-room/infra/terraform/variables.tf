variable "project_id" {
  description = "Target Google Cloud Project ID"
  type        = string
}

variable "region" {
  description = "Primary GCP region for Cloud Run, Firestore, Cloud Workflows, and Vertex AI"
  type        = string
  default     = "us-central1"
}

variable "bq_location" {
  description = "BigQuery multi-region or region location"
  type        = string
  default     = "US"
}

variable "bq_dataset" {
  description = "BigQuery dataset ID for ACC-04 operational telemetry and public intel"
  type        = string
  default     = "acc04_ops_war_room"
}

variable "firestore_database" {
  description = "Dedicated named Firestore Native database ID for two-click approval & saga audit state"
  type        = string
  default     = "acc04-ops-war-room"
}

variable "app_env" {
  description = "Environment label (dev, demo, staging, prod)"
  type        = string
  default     = "demo"
}

variable "container_image" {
  description = "Full Artifact Registry container image URI built from Dockerfile"
  type        = string
}

variable "model_armor_template_id" {
  description = "Dedicated Google Cloud Model Armor template ID"
  type        = string
  default     = "acc04-ops-war-room-guardrail"
}

variable "access_mode" {
  description = "Live service access policy: 'iap' (recommended) or 'public'"
  type        = string
  default     = "iap"

  validation {
    condition     = contains(["iap", "public"], var.access_mode)
    error_message = "access_mode must be 'iap' or 'public'."
  }
}

variable "iap_members" {
  description = "IAM principals granted Cloud IAP access when access_mode = 'iap'"
  type        = list(string)
  default     = []
}

variable "deploy_replay_service" {
  description = "Deploy a separate zero-credential public Replay Cloud Run service with a role-less SA"
  type        = bool
  default     = true
}

variable "enable_enterprise_scale" {
  description = "Tier-2 Enterprise upgrade toggle: warm Cloud Run (min_instances=1), higher concurrency, and enterprise API enablement"
  type        = bool
  default     = false
}
