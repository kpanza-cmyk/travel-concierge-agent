output "agent_service_account_email" {
  description = "Least-privilege runtime service account email."
  value       = google_service_account.concierge_agent.email
}

output "staging_bucket_url" {
  description = "GCS staging bucket URI used by ADK and Agent Engine deployments."
  value       = google_storage_bucket.agent_staging.url
}

output "artifact_registry_repo" {
  description = "Artifact Registry Docker repository path."
  value       = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.agent_images.repository_id}"
}

output "reasoning_engine_name" {
  description = "Provisioned Vertex AI Agent Engine resource name."
  value       = google_vertex_ai_reasoning_engine.travel_concierge.name
}

output "cloud_sql_connection_name" {
  description = "Cloud SQL PostgreSQL connection name for ADK DatabaseSessionService."
  value       = google_sql_database_instance.session_db.connection_name
}

output "secret_ids" {
  description = "Provisioned Secret Manager secret identifiers."
  value       = [for s in google_secret_manager_secret.concierge_secrets : s.secret_id]
}
