variable "project_id" {
  description = "Google Cloud Project ID where the Family Travel Concierge resources will be provisioned."
  type        = string
}

variable "region" {
  description = "Google Cloud region for Vertex AI Agent Engine, Cloud Run, and Cloud SQL."
  type        = string
  default     = "us-central1"
}

variable "environment" {
  description = "Deployment environment label (dev, staging, prod)."
  type        = string
  default     = "dev"

  validation {
    condition     = contains(["dev", "staging", "prod"], var.environment)
    error_message = "environment must be one of: dev, staging, prod."
  }
}

variable "agent_display_name" {
  description = "Display name for the Vertex AI Agent Engine resource."
  type        = string
  default     = "family-travel-concierge-agent"
}

variable "fast_model" {
  description = "Gemini Flash model ID for low-latency dispatch, lookups, and calendar tasks."
  type        = string
  default     = "gemini-2.5-flash"
}

variable "reasoning_model" {
  description = "Gemini Pro model ID for multi-day itinerary planning and reservation tradeoffs."
  type        = string
  default     = "gemini-2.5-pro"
}

variable "db_tier" {
  description = "Cloud SQL PostgreSQL tier backing ADK DatabaseSessionService."
  type        = string
  default     = "db-f1-micro"
}

variable "enable_cloud_dlp" {
  description = "Enable Google Cloud Sensitive Data Protection (DLP) PII scrubbing in runtime."
  type        = bool
  default     = true
}

variable "enable_model_armor" {
  description = "Enable Google Cloud Model Armor guardrail screening in runtime."
  type        = bool
  default     = false
}

variable "container_image" {
  description = "Container image URI pushed to Artifact Registry for Cloud Run deployment."
  type        = string
  default     = ""
}
