# Deployment & Infrastructure Guide (Terraform, ADK CLI & Agent Starter Pack)

This guide covers provisioning cloud resources with **Terraform**, configuring **Google Cloud Secret Manager** (zero hardcoded credentials), enabling live **Google Calendar** sync, and deploying with **Google ADK CLI** or **Agent Starter Pack CLI**.

---

## 1. Provision GCP Resources with Terraform (IaC)

The `infra/terraform/` module declaratively provisions:
- Required GCP APIs (`aiplatform`, `secretmanager`, `dlp`, `cloudtrace`, `logging`, `modelarmor`, `run`, `artifactregistry`, `sqladmin`)
- Least-privilege Runtime Service Account (`travel-concierge-<env>`) and granular IAM roles
- Secret Manager secret containers (`google-calendar-oauth-credentials`, `session-db-url`, `gemini-api-key`)
- GCS staging bucket with uniform bucket-level access & versioning
- Cloud SQL PostgreSQL 16 instance for ADK `DatabaseSessionService`
- Artifact Registry Docker repository, `google_vertex_ai_reasoning_engine` (Vertex AI Agent Engine), and optional Cloud Run v2 API service

```bash
cd infra/terraform
cp terraform.tfvars.example terraform.tfvars
# Edit terraform.tfvars with your GCP project_id and region (file is gitignored)

terraform init
terraform fmt -check -recursive
terraform validate
terraform plan -out=tfplan
terraform apply tfplan
```

---

## 2. Populate Secrets in Google Cloud Secret Manager

Never commit secrets to Git or Terraform `.tfvars`. Populate secret versions out-of-band after Terraform creates the secret containers:

```bash
# Cloud SQL SQLAlchemy connection string for DatabaseSessionService
printf 'postgresql+asyncpg://USER:PASSWORD@HOST:5432/travel_concierge' | \
  gcloud secrets versions add session-db-url --data-file=-

# Optional: Google Calendar OAuth authorized-user JSON to enable CALENDAR_BACKEND=google_calendar
gcloud secrets versions add google-calendar-oauth-credentials \
  --data-file=/secure/local/path/calendar_oauth_token.json
```

When `CALENDAR_BACKEND=google_calendar` is set, `travel_concierge/tools/calendar_tools.py` retrieves the OAuth credentials exclusively through `SecretProvider.get_json_secret("google-calendar-oauth-credentials")` with in-memory TTL caching and zero secret logging.

---

## 3. Deploy Using Google ADK CLI

### Local Dev Server & Interactive CLI

```bash
# Start ADK developer web UI
adk web .

# Run in terminal
adk run travel_concierge

# Run golden evaluation suite against Vertex AI / Gemini
adk eval travel_concierge eval/datasets/family_concierge.evalset.json \
  --config_file_path=eval/eval_config.json
```

### Deploy to Vertex AI Agent Engine (`adk deploy`)

```bash
adk deploy agent_engine \
  --project="${GOOGLE_CLOUD_PROJECT}" \
  --region="${GOOGLE_CLOUD_LOCATION}" \
  --staging_bucket="gs://${GOOGLE_CLOUD_PROJECT}-travel-concierge-staging-dev" \
  --display_name="family-travel-concierge-agent" \
  travel_concierge
```

Or deploy via the programmatic `AdkApp` wrapper (`deployment/deploy_agent_engine.py`):

```bash
export VERTEX_STAGING_BUCKET="gs://${GOOGLE_CLOUD_PROJECT}-travel-concierge-staging-dev"
python deployment/deploy_agent_engine.py
```

### Deploy to Cloud Run (`adk deploy cloud_run`)

```bash
adk deploy cloud_run \
  --project="${GOOGLE_CLOUD_PROJECT}" \
  --region="${GOOGLE_CLOUD_LOCATION}" \
  --service_name="travel-concierge-api" \
  --with_ui \
  travel_concierge
```

---

## 4. Using the Agent Starter Pack CLI (`agent-starter-pack`)

This repository follows the Google Cloud **Agent Starter Pack** layout conventions (`travel_concierge/agent.py`, `infra/terraform/`, `eval/`, `.github/workflows/ci.yml`). You can use the official **Agent Starter Pack CLI** to bootstrap CI/CD pipelines, enhance an existing ADK repository with Cloud Build / Terraform templates, or scaffold companion agents:

```bash
# Enhance an existing ADK project with Vertex AI Agent Engine / Cloud Run deployment scaffolding
uvx agent-starter-pack enhance --adk

# Configure automated Cloud Build or GitHub Actions staging/prod CI/CD pipelines
uvx agent-starter-pack setup-cicd --cicd-runner github_actions

# Or create a companion template agent from scratch
uvx agent-starter-pack create my-companion-agent -a adk_base -d agent_engine
```

---

## 5. Enabling Google Cloud Model Armor & Cloud DLP in Production

Set the following runtime environment variables (managed declaratively in `infra/terraform/agent_engine.tf`):

```bash
APP_ENVIRONMENT=production
ALLOW_ENV_SECRET_FALLBACK=false
ENABLE_CLOUD_DLP=true
ENABLE_CLOUD_TRACE=true
ENABLE_MODEL_ARMOR=true
MODEL_ARMOR_PROMPT_TEMPLATE="projects/${GOOGLE_CLOUD_PROJECT}/locations/${GOOGLE_CLOUD_LOCATION}/templates/concierge-prompt"
MODEL_ARMOR_RESPONSE_TEMPLATE="projects/${GOOGLE_CLOUD_PROJECT}/locations/${GOOGLE_CLOUD_LOCATION}/templates/concierge-response"
```
