variable "project_id" {
  description = "Target Google Cloud Project ID"
  type        = string
}

variable "region" {
  description = "Primary GCP region for Cloud Run, Firestore, Cloud Workflows, Model Armor, and Artifact Registry"
  type        = string
  default     = "us-central1"
}

variable "bq_location" {
  description = "BigQuery & BigLake multi-region or region location"
  type        = string
  default     = "US"
}

variable "bq_dataset" {
  description = "BigQuery dataset ID for ACC-02 native tables, BigLake Parquet tables, and BQML models"
  type        = string
  default     = "acc02_lakehouse_mlops"
}

variable "biglake_connection" {
  description = "BigQuery Cloud Resource connection ID for BigLake Parquet federation"
  type        = string
  default     = "acc02-biglake-conn"
}

variable "firestore_database" {
  description = "Dedicated named Firestore Native database ID for MLOps drift & two-click CT promotion ledger"
  type        = string
  default     = "acc02-lakehouse-mlops"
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
  default     = "acc02-lakehouse-mlops-guardrail"
}

variable "max_bytes_billed" {
  description = "Hard per-query BigQuery dry-run byte cap in bytes (default 100 MiB)"
  type        = number
  default     = 104857600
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
  description = "Deploy a separate zero-credential Replay Cloud Run service with a role-less SA"
  type        = bool
  default     = true
}

variable "enable_enterprise_scale" {
  description = "Tier-2 Enterprise upgrade toggle: warm Cloud Run (min_instances=1), Dataplex Universal Catalog API, and Private VPC access"
  type        = bool
  default     = false
}
