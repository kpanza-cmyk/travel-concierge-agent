resource "google_artifact_registry_repository" "agent_images" {
  location      = var.region
  repository_id = "travel-concierge-${var.environment}"
  description   = "Container images for the Family Travel Concierge ADK agent."
  format        = "DOCKER"

  depends_on = [google_project_service.enabled_apis]
}

# Managed Vertex AI Agent Engine resource supporting managed sessions and Memory Bank.
resource "google_vertex_ai_reasoning_engine" "travel_concierge" {
  provider     = google-beta
  project      = var.project_id
  region       = var.region
  display_name = "${var.agent_display_name}-${var.environment}"
  description  = "Multi-agent Family Travel Concierge built with Google ADK."

  spec {
    service_account = google_service_account.concierge_agent.email

    deployment_spec {
      env {
        name  = "GOOGLE_GENAI_USE_VERTEXAI"
        value = "true"
      }
      env {
        name  = "CONCIERGE_FAST_MODEL"
        value = var.fast_model
      }
      env {
        name  = "CONCIERGE_REASONING_MODEL"
        value = var.reasoning_model
      }
      env {
        name  = "ENABLE_CLOUD_DLP"
        value = tostring(var.enable_cloud_dlp)
      }
      env {
        name  = "ENABLE_CLOUD_TRACE"
        value = "true"
      }
      env {
        name  = "ENABLE_MODEL_ARMOR"
        value = tostring(var.enable_model_armor)
      }
      env {
        name  = "ALLOW_ENV_SECRET_FALLBACK"
        value = "false"
      }
    }
  }

  depends_on = [
    google_project_service.enabled_apis,
    google_project_iam_member.concierge_agent_roles,
    google_storage_bucket.agent_staging,
  ]
}

# Optional Cloud Run service deployed once a container image is built and pushed.
resource "google_cloud_run_v2_service" "travel_concierge_api" {
  count    = var.container_image != "" ? 1 : 0
  name     = "travel-concierge-api-${var.environment}"
  location = var.region
  ingress  = "INGRESS_TRAFFIC_ALL"

  template {
    service_account = google_service_account.concierge_agent.email

    containers {
      image = var.container_image

      env {
        name  = "APP_ENVIRONMENT"
        value = var.environment == "prod" ? "production" : "staging"
      }
      env {
        name  = "GOOGLE_CLOUD_PROJECT"
        value = var.project_id
      }
      env {
        name  = "GOOGLE_CLOUD_LOCATION"
        value = var.region
      }
      env {
        name  = "SESSION_BACKEND"
        value = "database"
      }
      env {
        name  = "ENABLE_CLOUD_DLP"
        value = tostring(var.enable_cloud_dlp)
      }
      env {
        name  = "ENABLE_CLOUD_TRACE"
        value = "true"
      }
      env {
        name  = "ALLOW_ENV_SECRET_FALLBACK"
        value = "false"
      }
      env {
        name = "SESSION_DB_URL"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.concierge_secrets["session-db-url"].secret_id
            version = "latest"
          }
        }
      }
    }
  }

  depends_on = [
    google_project_service.enabled_apis,
    google_secret_manager_secret_iam_member.agent_secret_access,
  ]
}
