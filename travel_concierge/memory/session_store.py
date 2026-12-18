"""Persistent ADK SessionService and MemoryService factories.

Connects the ADK Runner to durable storage across turns and restarts:
- Production GCP: VertexAiSessionService + VertexAiMemoryBankService (Agent Engine)
  or DatabaseSessionService (Cloud SQL PostgreSQL via Secret Manager)
- Local default: SqliteSessionService / DatabaseSessionService backed by SQLite
"""

from __future__ import annotations

from typing import Any

from travel_concierge.config.settings import AppSettings, get_settings
from travel_concierge.observability.logging import get_logger
from travel_concierge.security.secret_manager import SecretProvider, get_secret_provider

logger = get_logger(__name__)


def create_session_service(
    settings: AppSettings | None = None,
    secret_provider: SecretProvider | None = None,
) -> Any:
    """Instantiate the configured persistent ADK SessionService."""
    active_settings = settings or get_settings()
    secrets = secret_provider or get_secret_provider()

    if active_settings.session_backend == "vertex_agent_engine":
        from google.adk.sessions import VertexAiSessionService

        if not (active_settings.google_cloud_project and active_settings.vertex_agent_engine_id):
            raise ValueError(
                "SESSION_BACKEND='vertex_agent_engine' requires GOOGLE_CLOUD_PROJECT "
                "and VERTEX_AGENT_ENGINE_ID."
            )
        logger.info(
            "session_service_configured",
            backend="vertex_agent_engine",
            location=active_settings.google_cloud_location,
        )
        return VertexAiSessionService(
            project=active_settings.google_cloud_project,
            location=active_settings.google_cloud_location,
            agent_engine_id=active_settings.vertex_agent_engine_id,
        )

    if active_settings.session_backend == "database":
        from google.adk.sessions import DatabaseSessionService

        db_url = secrets.get_secret(
            active_settings.session_db_url_secret_id,
            env_var_fallback="SESSION_DB_URL",
            required=False,
        )
        if not db_url:
            active_settings.session_db_path.parent.mkdir(parents=True, exist_ok=True)
            db_url = f"sqlite+aiosqlite:///{active_settings.session_db_path.resolve()}"
        logger.info("session_service_configured", backend="database")
        return DatabaseSessionService(db_url=db_url)

    if active_settings.session_backend == "sqlite":
        active_settings.session_db_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            from google.adk.sessions.sqlite_session_service import SqliteSessionService

            logger.info(
                "session_service_configured",
                backend="sqlite",
                db_path=str(active_settings.session_db_path),
            )
            return SqliteSessionService(db_path=str(active_settings.session_db_path))
        except ImportError:
            from google.adk.sessions import DatabaseSessionService

            db_url = f"sqlite+aiosqlite:///{active_settings.session_db_path.resolve()}"
            logger.info(
                "session_service_configured",
                backend="database_sqlite_fallback",
                db_path=str(active_settings.session_db_path),
            )
            return DatabaseSessionService(db_url=db_url)

    from google.adk.sessions import InMemorySessionService

    logger.info("session_service_configured", backend="in_memory")
    return InMemorySessionService()


def create_memory_service(settings: AppSettings | None = None) -> Any:
    """Instantiate VertexAiMemoryBankService when deployed to Agent Engine, else InMemory."""
    active_settings = settings or get_settings()

    if active_settings.google_cloud_project and active_settings.vertex_agent_engine_id:
        from google.adk.memory import VertexAiMemoryBankService

        logger.info(
            "memory_service_configured",
            backend="vertex_ai_memory_bank",
            location=active_settings.google_cloud_location,
        )
        return VertexAiMemoryBankService(
            project=active_settings.google_cloud_project,
            location=active_settings.google_cloud_location,
            agent_engine_id=active_settings.vertex_agent_engine_id,
        )

    from google.adk.memory import InMemoryMemoryService

    logger.info("memory_service_configured", backend="in_memory_plus_sqlite_vector_store")
    return InMemoryMemoryService()
