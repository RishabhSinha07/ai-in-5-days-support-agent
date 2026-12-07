output "runtime_service_account_email" {
  description = "Least-privilege service account attached to the NovaCart agent runtime."
  value       = google_service_account.agent_runtime.email
}

output "artifact_registry_repository" {
  description = "Artifact Registry repository name for agent container images."
  value       = google_artifact_registry_repository.agent_repo.name
}

output "cloud_run_service_uri" {
  description = "Deployed Cloud Run service URL."
  value       = google_cloud_run_v2_service.agent_service.uri
}

output "secret_manager_ids" {
  description = "Secret Manager secret IDs provisioned for runtime injection."
  value = [
    google_secret_manager_secret.refund_webhook_secret.secret_id,
    google_secret_manager_secret.session_db_url.secret_id,
  ]
}
