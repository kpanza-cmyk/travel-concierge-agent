"""Programmatic Vertex AI Agent Engine deployment wrapper using AdkApp.

Prefer Terraform (`infra/terraform/agent_engine.tf`) or `adk deploy agent_engine` for
repeatable production rollouts; this script demonstrates the Vertex AI SDK `AdkApp`
entrypoint with OpenTelemetry tracing enabled and zero hardcoded credentials.
"""

from __future__ import annotations

import os

from travel_concierge.agent import build_concierge_app
from travel_concierge.config.settings import get_settings
from travel_concierge.observability.logging import get_logger

logger = get_logger(__name__)


def build_agent_engine_app():
    """Wrap the Family Travel Concierge ADK App in Vertex AI Agent Engine's AdkApp."""
    from vertexai.agent_engines import AdkApp

    adk_app = build_concierge_app()
    return AdkApp(app=adk_app, enable_tracing=True)


def deploy() -> str:
    """Deploy the wrapped AdkApp to Vertex AI Agent Engine using ADC credentials."""
    import vertexai
    from vertexai import agent_engines

    settings = get_settings()
    project = settings.google_cloud_project
    staging_bucket = os.getenv("VERTEX_STAGING_BUCKET")
    if not project or not staging_bucket:
        raise ValueError(
            "Set GOOGLE_CLOUD_PROJECT and VERTEX_STAGING_BUCKET (e.g. gs://<bucket>) "
            "before running deployment/deploy_agent_engine.py."
        )

    vertexai.init(
        project=project,
        location=settings.google_cloud_location,
        staging_bucket=staging_bucket,
    )
    adk_engine_app = build_agent_engine_app()
    remote_agent = agent_engines.create(
        agent_engine=adk_engine_app,
        display_name=f"{settings.app_name}-{settings.environment}",
        requirements=[
            "google-adk>=1.16.0",
            "pydantic>=2.9.0",
            "structlog>=24.4.0",
            "opentelemetry-api>=1.27.0",
            "opentelemetry-sdk>=1.27.0",
            "google-cloud-secret-manager>=2.21.0",
            "google-cloud-dlp>=3.25.0",
            "aiosqlite>=0.20.0",
        ],
    )
    logger.info(
        "agent_engine_deployed",
        resource_name=remote_agent.resource_name,
        location=settings.google_cloud_location,
    )
    return str(remote_agent.resource_name)


if __name__ == "__main__":
    deploy()
