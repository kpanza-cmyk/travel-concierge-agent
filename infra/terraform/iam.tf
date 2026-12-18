resource "google_service_account" "concierge_agent" {
  account_id   = "travel-concierge-${var.environment}"
  display_name = "Family Travel Concierge Agent Runtime (${var.environment})"
  description  = "Least-privilege runtime identity for Vertex AI, Secret Manager, Cloud DLP, Cloud Trace, and Cloud SQL."

  depends_on = [google_project_service.enabled_apis]
}

locals {
  agent_iam_roles = toset([
    "roles/aiplatform.user",
    "roles/cloudsql.client",
    "roles/cloudtrace.agent",
    "roles/dlp.user",
    "roles/logging.logWriter",
    "roles/secretmanager.secretAccessor",
  ])
}

resource "google_project_iam_member" "concierge_agent_roles" {
  for_each = local.agent_iam_roles

  project = var.project_id
  role    = each.value
  member  = "serviceAccount:${google_service_account.concierge_agent.email}"
}
