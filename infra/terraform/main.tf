# =============================================================================
# NovaCart Support & Refund Resolution Agent - Production Cloud Terraform IaC
# Blueprint provisioning GCP APIs, least-privilege IAM, Secret Manager,
# Artifact Registry, and Cloud Run service configuration.
# =============================================================================

locals {
  required_apis = toset([
    "aiplatform.googleapis.com",
    "secretmanager.googleapis.com",
    "dlp.googleapis.com",
    "cloudtrace.googleapis.com",
    "logging.googleapis.com",
    "run.googleapis.com",
    "artifactregistry.googleapis.com",
    "discoveryengine.googleapis.com",
  ])
}

resource "google_project_service" "enabled_apis" {
  for_each           = local.required_apis
  project            = var.project_id
  service            = each.value
  disable_on_destroy = false
}

# Least-privilege runtime service account
resource "google_service_account" "agent_runtime" {
  account_id   = "${var.service_name}-sa"
  display_name = "NovaCart Support Agent Runtime Service Account"
  description  = "Dedicated least-privilege identity for Vertex AI, Secret Manager, DLP, and Trace."
}

locals {
  runtime_roles = toset([
    "roles/aiplatform.user",
    "roles/cloudtrace.agent",
    "roles/logging.logWriter",
    "roles/dlp.user",
    "roles/discoveryengine.viewer",
  ])
}

resource "google_project_iam_member" "runtime_bindings" {
  for_each = local.runtime_roles
  project  = var.project_id
  role     = each.value
  member   = "serviceAccount:${google_service_account.agent_runtime.email}"
}

# Artifact Registry repository for agent container images
resource "google_artifact_registry_repository" "agent_repo" {
  location      = var.region
  repository_id = "novacart-agent"
  description   = "Container images for NovaCart Support & Refund Resolution Agent"
  format        = "DOCKER"

  depends_on = [google_project_service.enabled_apis]
}

# Secret Manager containers (secret versions are populated out-of-band, never in .tf)
resource "google_secret_manager_secret" "refund_webhook_secret" {
  secret_id = "novacart-refund-webhook-secret"

  replication {
    auto {}
  }

  depends_on = [google_project_service.enabled_apis]
}

resource "google_secret_manager_secret_iam_member" "refund_secret_accessor" {
  secret_id = google_secret_manager_secret.refund_webhook_secret.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.agent_runtime.email}"
}

resource "google_secret_manager_secret" "session_db_url" {
  secret_id = "novacart-session-db-url"

  replication {
    auto {}
  }

  depends_on = [google_project_service.enabled_apis]
}

resource "google_secret_manager_secret_iam_member" "session_db_secret_accessor" {
  secret_id = google_secret_manager_secret.session_db_url.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.agent_runtime.email}"
}

# Cloud Run v2 runtime service (production deployment target)
resource "google_cloud_run_v2_service" "agent_service" {
  name     = var.service_name
  location = var.region
  ingress  = "INGRESS_TRAFFIC_ALL"

  template {
    service_account = google_service_account.agent_runtime.email

    scaling {
      min_instance_count = 0
      max_instance_count = 5
    }

    containers {
      image = var.container_image

      env {
        name  = "GOOGLE_GENAI_USE_VERTEXAI"
        value = "TRUE"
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
        name  = "NOVACART_FAST_MODEL"
        value = "gemini-2.5-flash"
      }
      env {
        name  = "NOVACART_REASONING_MODEL"
        value = "gemini-2.5-pro"
      }
      env {
        name  = "NOVACART_HITL_REFUND_THRESHOLD_USD"
        value = tostring(var.hitl_refund_threshold_usd)
      }
      env {
        name  = "NOVACART_ENABLE_CLOUD_TRACE"
        value = "TRUE"
      }
      env {
        name  = "NOVACART_ENABLE_CLOUD_DLP"
        value = "TRUE"
      }
      env {
        name  = "NOVACART_USE_SECRET_MANAGER"
        value = "TRUE"
      }
      env {
        name  = "NOVACART_VERTEX_SEARCH_DATASTORE"
        value = var.vertex_search_datastore
      }
      env {
        name = "NOVACART_SESSION_DB_URL"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.session_db_url.secret_id
            version = "latest"
          }
        }
      }
    }
  }

  depends_on = [
    google_project_service.enabled_apis,
    google_secret_manager_secret_iam_member.refund_secret_accessor,
    google_secret_manager_secret_iam_member.session_db_secret_accessor,
  ]
}
