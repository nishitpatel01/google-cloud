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

variable "docai_location" {
  description = "Document AI processor multi-region location (us or eu)."
  type        = string
  default     = "us"
}

variable "env" {
  description = "Deployment environment label (dev, demo, staging, prod)."
  type        = string
  default     = "demo"
}

variable "image_uri" {
  description = "Container image URI in Artifact Registry (e.g., us-central1-docker.pkg.dev/PROJECT/acc01-packet-adjudicator/packet-adjudicator:v0.6.0)."
  type        = string
}

variable "enable_enterprise_scale" {
  description = "Tier-2 Enterprise upgrade toggle (warm min_instances=1, Cloud Healthcare FHIR R4 store, higher concurrency, optional Cloud IAP bindings)."
  type        = bool
  default     = false
}

variable "deploy_replay_service" {
  description = "Deploy companion zero-credential Replay Cloud Run service with role-less service account."
  type        = bool
  default     = true
}

variable "model_armor_template_id" {
  description = "Google Cloud Model Armor template ID."
  type        = string
  default     = "acc01-packet-adjudicator-guardrail"
}

variable "iap_members" {
  description = "Optional list of IAM members granted roles/iap.httpsResourceAccessor when enable_enterprise_scale=true (e.g., ['user:reviewer@example.com'])."
  type        = list(string)
  default     = []
}
