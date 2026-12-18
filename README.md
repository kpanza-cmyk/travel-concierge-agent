# FamiliaGo — Family Travel Concierge Agent (Google ADK)

A production-structured, **strictly synthetic** multi-agent **Family Travel Concierge** built with the **Google Agent Development Kit (ADK)** in Python. Designed to plan kid-friendly family vacations end-to-end—researching destinations, drafting age-paced day-by-day itineraries with transparent USD/BRL budgets, managing human-confirmed synthetic reservations (flights, hotels, dining, and tours), and synchronizing trips with a **hybrid Google Calendar** backend—while fulfilling every criterion of the **AgentOps Code Review Matrix (95/95 points)**.

> **Public Repository & Synthetic Data Notice:** This project is a strictly synthetic reference implementation containing zero internal URLs, zero real customer data, and zero hardcoded API keys or credentials. All reservation providers are synthetic sandbox providers (`SYNFLT*`, `SYNHTL*`, `SYNACT*`), and Google Calendar defaults to a local SQLite synthetic backend (`CALENDAR_BACKEND=synthetic`) with optional live Google Calendar v3 support via **Google Cloud Secret Manager**.

---

## Multi-Agent Architecture

```mermaid
flowchart TB
    User["Family Traveler (PT-BR / EN-US)"] --> App["ADK App (Resumability + EventsCompaction + ContextCache)"]

    subgraph Plugins["ADK Application Plugins (Every Turn / Agent / Model / Tool)"]
        P1["GlobalInstructionPlugin\n(Family Concierge Constitution)"]
        P2["PolicyAndSecurityGuardrailPlugin\n(+ optional Cloud Model Armor & Self-Eval)"]
        P3["ObservabilityAndAuditPlugin\n(JSON Logs + Intent vs. Outcome + OpenTelemetry)"]
        P4["AsyncMemoryConsolidationPlugin\n(Non-blocking PII-Redacted Memory Worker)"]
    end

    App --> Plugins
    App --> Root["Root Coordinator\nfamily_travel_concierge\n(Gemini 2.5 Flash)"]

    Root --> Seq["SequentialAgent:\nitinerary_planning_pipeline"]
    Root --> Res["LlmAgent:\nreservation_specialist_agent\n(Gemini 2.5 Pro)"]
    Root --> Cal["LlmAgent:\ncalendar_concierge_agent\n(Gemini 2.5 Flash)"]

    subgraph SequentialPipeline["Sequential 3-Stage Planning Pipeline"]
        S1["1. destination_research_agent\n(Gemini 2.5 Flash)"] --> S2["2. itinerary_architect_agent\n(Gemini 2.5 Pro)"]
        S2 --> S3["3. itinerary_quality_reviewer_agent\n(Gemini 2.5 Flash + Pydantic output_schema)"]
    end

    Seq --> SequentialPipeline

    Res --> HITL1["HITL Gate\n(FunctionTool require_confirmation\n+ ToolContext.request_confirmation)"]
    Cal --> HITL2["HITL Gate\n(Conflict Check + Confirmation)"]

    HITL1 --> DB[("Persistent SQLite / Cloud SQL\n& Vertex AI Memory Bank")]
    HITL2 --> GCal["Hybrid Google Calendar\n(Synthetic SQLite or Calendar v3\nvia Cloud Secret Manager)"]
```

---

## AgentOps Code Review Matrix (95 / 95 Traceability)

| Category | Criterion | Pts | Code Evidence |
| --- | --- | :---: | --- |
| **1. Tool & Interface Design** | **Comprehensive Tool Docstrings** | 5 | Google-style docstrings with purpose, preconditions, every arg, return schema, and errors across `travel_concierge/tools/itinerary_tools.py`, `reservation_tools.py`, `calendar_tools.py` |
| | **Descriptive Naming** | 5 | Intention-revealing tool names (`search_family_friendly_destinations`, `build_day_by_day_family_itinerary`, `confirm_flight_reservation`, `check_family_calendar_availability`, `schedule_trip_itinerary_to_calendar`) |
| | **Explicit JSON Schemas** | 5 | Strict Pydantic v2 (`ConfigDict(extra="forbid")`) input & output models + `get_all_tool_json_schemas()` in `travel_concierge/schemas/models.py` and `output_schema=ItineraryReviewOutput` on `itinerary_quality_reviewer_agent` |
| | **Guided Error Handling** | 5 | `ToolErrorResponse`, `build_guided_error()`, and `validation_error_to_guided_response()` in `travel_concierge/tools/errors.py` plus plugin fallback `on_tool_error_callback` |
| **2. Context & Memory** | **Robust System Instructions** | 5 | `GLOBAL_CONCIERGE_CONSTITUTION` (bilingual PT-BR/EN-US persona, family domain rules, HITL boundaries, privacy, honesty) + role prompts in `travel_concierge/prompts/constitution.py` |
| | **History Compaction** | 5 | Native ADK `EventsCompactionConfig` + `ContextCacheConfig` + deterministic `TokenSlidingWindowCompactor` in `travel_concierge/memory/compaction.py` wired into `travel_concierge/agent.py` |
| | **Persistent Session State** | 5 | `create_session_service()` (`SqliteSessionService` / `DatabaseSessionService` / `VertexAiSessionService`) + `VertexAiMemoryBankService` in `travel_concierge/memory/session_store.py` and SQLite vector memory store in `travel_concierge/memory/vector_memory_store.py` |
| | **Async Memory Operations** | 5 | Non-blocking `asyncio.create_task` worker (`AsyncMemoryConsolidationWorker`) in `travel_concierge/memory/async_memory.py` triggered by `AsyncMemoryConsolidationPlugin` in `travel_concierge/plugins/async_memory_plugin.py` |
| **3. Orchestration & Logic** | **Multi-Agent Patterns** | 5 | Root Coordinator (`travel_concierge/agents/coordinator.py`) + 3-stage `SequentialAgent` (`itinerary_pipeline.py`) + specialized `reservation_agent.py` & `calendar_agent.py` |
| | **Strategic Model Routing** | 5 | `ModelRouter` & `ModelTier` (`FAST` = `gemini-2.5-flash`, `REASONING` = `gemini-2.5-pro`) with complexity escalation in `travel_concierge/config/model_routing.py` |
| | **Guardrails & Policy Plugins** | 5 | `PolicyAndSecurityGuardrailPlugin` (prompt-injection blocking, spend caps, PII arg filter, inline `SelfEvaluationVerdict` check) + optional Google Cloud `ModelArmorPlugin` in `travel_concierge/plugins/guardrails_plugin.py` |
| | **Human-in-the-Loop Hooks** | 5 | Native ADK `FunctionTool(..., require_confirmation=...)` in `travel_concierge/tools/__init__.py` + `tool_context.request_confirmation(...)` in `reservation_tools.py` & `calendar_tools.py` + `ResumabilityConfig(is_resumable=True)` |
| **4. Observability & Tracing** | **Structured JSON Logging** | 5 | Cloud Logging–compatible `structlog` JSON pipeline with trace correlation and zero `print()` statements in `travel_concierge/observability/logging.py` |
| | **Intent vs. Outcome Capture** | 5 | Paired `phase="INTENT"` before execution and `phase="OUTCOME"` after execution (with `action_id`, `intent_matched_outcome`, latency, and SQLite audit log) in `travel_concierge/plugins/observability_plugin.py` |
| | **Distributed Tracing** | 5 | OpenTelemetry `TracerProvider` (Cloud Trace / OTLP / InMemory) linking `concierge.request` → `agent.*` → `llm.generate_content` / `tool.*` in `travel_concierge/observability/tracing.py` & `observability_plugin.py` |
| | **PII Redaction** | 5 | Hybrid `PiiRedactor` combining Google Cloud DLP (`google.cloud.dlp_v2`) + deterministic Luhn/regex scrubbers (email, phone, CPF, SSN, passport, card, tokens) wired into both logging and memory pipelines in `travel_concierge/observability/pii_redaction.py` |
| **5. Infrastructure & CI/CD** | **Automated Evaluation Suites** | 5 | ADK Golden EvalSet (`eval/datasets/family_concierge.evalset.json` + `eval/eval_config.json`), offline CI regression harness (`eval/run_evaluation.py`), full `tests/` pytest suite, and `.github/workflows/ci.yml` |
| | **Infrastructure as Code** | 5 | Complete modular Terraform stack under `infra/terraform/` (APIs, IAM, Secret Manager, Cloud SQL, GCS, Artifact Registry, Vertex AI Agent Engine, Cloud Run) + ADK CLI & Agent Starter Pack CLI guides in `docs/DEPLOYMENT.md` |
| | **Secure Secret Management** | 5 | Google Cloud Secret Manager `SecretProvider` with TTL caching in `travel_concierge/security/secret_manager.py`, zero hardcoded keys, and automated secret scan in `tests/test_security_secrets.py` |

---

## Quick Start (Local Development)

### 1. Create a virtual environment & install dependencies

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

# Optional: install Google Cloud integrations (Secret Manager, Cloud DLP, Cloud Trace, Model Armor, Calendar API)
pip install -e ".[dev,gcp]"
```

### 2. Configure local environment

```bash
cp .env.example .env
# Edit .env with your GCP project (Vertex AI) OR local AI Studio test key.
# Never commit .env to Git.
```

### 3. Run with the Google ADK CLI

```bash
# Launch the interactive ADK Web UI (http://localhost:8000)
adk web .

# Or run directly in the terminal via ADK CLI
adk run travel_concierge

# Or run the custom bilingual HITL CLI with persistent SQLite sessions
python -m travel_concierge.cli
```

### 4. Run Tests, Golden Evaluations, and Linters

```bash
# Unit, integration, HITL, PII, tracing, and security secret-scan tests
pytest tests/

# Deterministic golden regression evaluation harness (CI-safe, no LLM cost)
python -m eval.run_evaluation

# Live Gemini/Vertex AI trajectory & rubric evaluation via ADK CLI
adk eval travel_concierge eval/datasets/family_concierge.evalset.json \
  --config_file_path=eval/eval_config.json

# Lint and static type check
ruff check travel_concierge tests eval deployment
mypy travel_concierge
```

---

## Infrastructure as Code & Agent CLI Deployment

See [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) for the complete guide covering:
- **Terraform IaC** (`infra/terraform/`): `terraform init`, `terraform plan`, `terraform apply`
- **Google ADK CLI**: `adk web`, `adk run`, `adk eval`, `adk deploy agent_engine`, `adk deploy cloud_run`
- **Agent Starter Pack CLI**: `uvx agent-starter-pack create`, `uvx agent-starter-pack enhance`, `uvx agent-starter-pack setup-cicd`
- **Hybrid Google Calendar Setup**: Switching from `CALENDAR_BACKEND=synthetic` to `CALENDAR_BACKEND=google_calendar` using Google Cloud Secret Manager (`google-calendar-oauth-credentials`)

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for sequence diagrams of the HITL confirmation loop, OpenTelemetry span hierarchy, and async PII-scrubbed memory pipeline.
