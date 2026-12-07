variable "project_id" {
  description = "Target Google Cloud project ID (supply via terraform.tfvars; never commit real IDs)."
  type        = string
}

variable "region" {
  description = "Google Cloud region for Cloud Run, Artifact Registry, and Vertex AI."
  type        = string
  default     = "us-central1"
}

variable "environment" {
  description = "Deployment environment label (e.g., sandbox, staging, prod)."
  type        = string
  default     = "sandbox"
}

variable "service_name" {
  description = "Cloud Run service name for the NovaCart Support Agent."
  type        = string
  default     = "novacart-support-agent"
}

variable "container_image" {
  description = "Container image URI built and pushed to Artifact Registry."
  type        = string
  default     = "us-central1-docker.pkg.dev/your-gcp-project-id/novacart-agent/novacart-support-agent:latest"
}

variable "hitl_refund_threshold_usd" {
  description = "Autonomous cash refund ceiling in USD before HITL confirmation is required."
  type        = number
  default     = 100.0
}

variable "vertex_search_datastore" {
  description = "Optional Vertex AI Search datastore resource name for policy RAG."
  type        = string
  default     = ""
}
