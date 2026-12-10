variable "project_id" {
  description = "Target Google Cloud project ID."
  type        = string
}

variable "region" {
  description = "Primary Google Cloud region for Cloud Run, Firestore, and Artifact Registry."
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
  description = "Container image URI in Artifact Registry (e.g., us-central1-docker.pkg.dev/PROJECT/acc03-support-agent-assist/support-agent-assist:v0.6.0)."
  type        = string
}

variable "enable_enterprise_scale" {
  description = "Tier-2 Enterprise upgrade toggle (warm min_instances=1, Cloud IAP, higher concurrency, optional Vertex AI Search / CCAI)."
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
  default     = "acc03-support-agent-assist-guardrail"
}
