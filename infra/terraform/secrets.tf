# Secret Manager secret containers ONLY — secret payloads are populated out-of-band
# via `gcloud secrets versions add` so zero credentials ever enter Terraform state or Git.

locals {
  secret_ids = toset([
    "google-calendar-oauth-credentials",
    "session-db-url",
    "gemini-api-key",
  ])
}

resource "google_secret_manager_secret" "concierge_secrets" {
  for_each = local.secret_ids

  project   = var.project_id
  secret_id = each.value

  labels = {
    app         = "family-travel-concierge"
    environment = var.environment
    managed_by  = "terraform"
  }

  replication {
    auto {}
  }

  depends_on = [google_project_service.enabled_apis]
}

resource "google_secret_manager_secret_iam_member" "agent_secret_access" {
  for_each = google_secret_manager_secret.concierge_secrets

  project   = var.project_id
  secret_id = each.value.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.concierge_agent.email}"
}
