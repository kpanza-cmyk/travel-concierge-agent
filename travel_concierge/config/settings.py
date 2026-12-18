"""Application configuration loaded from environment variables and Secret Manager.

No API keys, OAuth client secrets, or database credentials are hardcoded anywhere
in this module. Sensitive values are resolved lazily through SecretProvider.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


class AppSettings(BaseModel):
    """Typed runtime settings for the Family Travel Concierge application."""

    model_config = ConfigDict(extra="forbid")

    app_name: str = Field(
        default="travel_concierge",
        description="ADK App name matching the agent directory for CLI discovery and telemetry.",
    )
    app_version: str = Field(
        default="1.0.0",
        description="Semantic version attached to OpenTelemetry resource attributes.",
    )
    environment: Literal["development", "staging", "production", "test"] = Field(
        default="development",
        description="Deployment environment controlling secret fallback and exporters.",
    )

    # Google Cloud / Vertex AI configuration
    google_cloud_project: str | None = Field(
        default=None,
        description="GCP Project ID for Vertex AI, Secret Manager, Cloud DLP, and Cloud Trace.",
    )
    google_cloud_location: str = Field(
        default="us-central1",
        description="GCP region for Vertex AI models and Agent Engine.",
    )
    use_vertex_ai: bool = Field(
        default=True,
        description="Use Vertex AI backend when True, or Google AI Studio when False.",
    )
    vertex_agent_engine_id: str | None = Field(
        default=None,
        description="Optional Vertex AI Agent Engine resource ID for managed sessions/memory.",
    )

    # Strategic model routing tiers
    fast_model: str = Field(
        default="gemini-2.5-flash",
        description="Low-latency Gemini model for routing, lookups, calendar ops, and self-eval.",
    )
    reasoning_model: str = Field(
        default="gemini-2.5-pro",
        description="High-reasoning Gemini model for multi-day itinerary optimization and bookings.",
    )

    # Persistent state & vector memory configuration
    session_backend: Literal["sqlite", "database", "vertex_agent_engine", "in_memory"] = Field(
        default="sqlite",
        description="ADK session persistence backend.",
    )
    session_db_path: Path = Field(
        default=Path("data/concierge_sessions.db"),
        description="Local SQLite file path for persistent ADK session storage.",
    )
    session_db_url_secret_id: str = Field(
        default="session-db-url",
        description="Secret Manager ID storing SQLAlchemy DB URL for Cloud SQL deployments.",
    )
    vector_memory_db_path: Path = Field(
        default=Path("data/family_memory.db"),
        description="Local SQLite database storing semantic memory vectors, bookings, and calendar.",
    )

    # Context compaction and caching configuration
    compaction_interval: int = Field(
        default=6,
        ge=1,
        description="Number of invocations between sliding-window ADK event compactions.",
    )
    compaction_overlap_size: int = Field(
        default=2,
        ge=0,
        description="Invocations retained as overlap across compacted summaries.",
    )
    compaction_token_threshold: int = Field(
        default=16_000,
        ge=512,
        description="Prompt token threshold that triggers post-invocation compaction.",
    )
    compaction_event_retention_size: int = Field(
        default=4,
        ge=1,
        description="Number of latest raw events preserved verbatim after token compaction.",
    )
    enable_context_caching: bool = Field(
        default=True,
        description="Enable ADK ContextCacheConfig for constitutional prompts and trip state.",
    )
    context_cache_min_tokens: int = Field(default=4096, ge=0)
    context_cache_ttl_seconds: int = Field(default=1800, gt=0)

    # Hybrid Google Calendar integration
    calendar_backend: Literal["synthetic", "google_calendar"] = Field(
        default="synthetic",
        description=(
            "Calendar execution mode: 'synthetic' persists events in local SQLite for safe "
            "offline testing/evaluation; 'google_calendar' invokes the Google Calendar v3 API "
            "using OAuth credentials retrieved from Secret Manager."
        ),
    )
    google_calendar_id: str = Field(
        default="primary",
        description="Target Google Calendar ID when calendar_backend='google_calendar'.",
    )
    google_calendar_secret_id: str = Field(
        default="google-calendar-oauth-credentials",
        description="Secret Manager secret ID holding Google Calendar OAuth token JSON.",
    )

    # Security, secret management, guardrails & HITL thresholds
    allow_env_secret_fallback: bool = Field(
        default=True,
        description="Allow environment variable fallback in local dev/test when Secret Manager is absent.",
    )
    enable_cloud_dlp: bool = Field(
        default=False,
        description="Invoke Google Cloud Sensitive Data Protection (Cloud DLP) for PII scrubbing.",
    )
    enable_model_armor: bool = Field(
        default=False,
        description="Enable Google Cloud Model Armor guardrail screening.",
    )
    model_armor_prompt_template: str | None = Field(
        default=None,
        description="Full resource name of the Model Armor prompt template.",
    )
    model_armor_response_template: str | None = Field(
        default=None,
        description="Full resource name of the Model Armor response template.",
    )
    max_single_booking_usd: float = Field(
        default=5000.0,
        gt=0,
        description="Policy guardrail ceiling for a single reservation without escalated approval.",
    )
    require_hitl_above_usd: float = Field(
        default=0.0,
        ge=0.0,
        description="USD threshold above which reservations enforce human-in-the-loop confirmation.",
    )

    # Observability & distributed tracing
    log_level: str = Field(default="INFO", description="Structured JSON logger level.")
    enable_cloud_trace: bool = Field(
        default=False,
        description="Export OpenTelemetry spans to Google Cloud Trace.",
    )
    otlp_endpoint: str | None = Field(
        default=None,
        description="Optional OTLP HTTP endpoint for OpenTelemetry span export.",
    )

    @classmethod
    def from_env(cls) -> AppSettings:
        """Build settings exclusively from environment variables with safe defaults."""
        raw_env = os.getenv("APP_ENVIRONMENT", "development").strip().lower()
        env_literal = raw_env if raw_env in {"development", "staging", "production", "test"} else "development"

        raw_session = os.getenv("SESSION_BACKEND", "sqlite").strip().lower()
        session_literal = (
            raw_session
            if raw_session in {"sqlite", "database", "vertex_agent_engine", "in_memory"}
            else "sqlite"
        )

        raw_calendar = os.getenv("CALENDAR_BACKEND", "synthetic").strip().lower()
        calendar_literal = raw_calendar if raw_calendar in {"synthetic", "google_calendar"} else "synthetic"

        return cls(
            environment=env_literal,  # type: ignore[arg-type]
            google_cloud_project=os.getenv("GOOGLE_CLOUD_PROJECT") or None,
            google_cloud_location=os.getenv("GOOGLE_CLOUD_LOCATION", "us-central1"),
            use_vertex_ai=_env_bool("GOOGLE_GENAI_USE_VERTEXAI", True),
            vertex_agent_engine_id=os.getenv("VERTEX_AGENT_ENGINE_ID") or None,
            fast_model=os.getenv("CONCIERGE_FAST_MODEL", "gemini-2.5-flash"),
            reasoning_model=os.getenv("CONCIERGE_REASONING_MODEL", "gemini-2.5-pro"),
            session_backend=session_literal,  # type: ignore[arg-type]
            session_db_path=Path(os.getenv("SESSION_DB_PATH", "data/concierge_sessions.db")),
            vector_memory_db_path=Path(os.getenv("VECTOR_MEMORY_DB_PATH", "data/family_memory.db")),
            compaction_interval=int(os.getenv("COMPACTION_INTERVAL", "6")),
            compaction_overlap_size=int(os.getenv("COMPACTION_OVERLAP_SIZE", "2")),
            compaction_token_threshold=int(os.getenv("COMPACTION_TOKEN_THRESHOLD", "16000")),
            compaction_event_retention_size=int(
                os.getenv("COMPACTION_EVENT_RETENTION_SIZE", "4")
            ),
            enable_context_caching=_env_bool("ENABLE_CONTEXT_CACHING", True),
            calendar_backend=calendar_literal,  # type: ignore[arg-type]
            google_calendar_id=os.getenv("GOOGLE_CALENDAR_ID", "primary"),
            google_calendar_secret_id=os.getenv(
                "GOOGLE_CALENDAR_SECRET_ID", "google-calendar-oauth-credentials"
            ),
            allow_env_secret_fallback=_env_bool("ALLOW_ENV_SECRET_FALLBACK", True),
            enable_cloud_dlp=_env_bool("ENABLE_CLOUD_DLP", False),
            enable_model_armor=_env_bool("ENABLE_MODEL_ARMOR", False),
            model_armor_prompt_template=os.getenv("MODEL_ARMOR_PROMPT_TEMPLATE") or None,
            model_armor_response_template=os.getenv("MODEL_ARMOR_RESPONSE_TEMPLATE") or None,
            max_single_booking_usd=float(os.getenv("MAX_SINGLE_BOOKING_USD", "5000.0")),
            require_hitl_above_usd=float(os.getenv("REQUIRE_HITL_ABOVE_USD", "0.0")),
            log_level=os.getenv("LOG_LEVEL", "INFO"),
            enable_cloud_trace=_env_bool("ENABLE_CLOUD_TRACE", False),
            otlp_endpoint=os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT") or None,
        )


@lru_cache(maxsize=1)
def get_settings() -> AppSettings:
    """Return cached application settings loaded from environment variables."""
    return AppSettings.from_env()
