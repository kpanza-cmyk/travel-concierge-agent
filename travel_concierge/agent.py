"""ADK Application entrypoint (`root_agent` and `app`) for CLI, Web UI, Eval, and Agent Engine.

Discovered automatically by `adk web .`, `adk run travel_concierge`, and `adk eval`.
Configures:
- Multi-agent Coordinator + SequentialAgent hierarchy with Flash/Pro model routing
- ADK EventsCompactionConfig + ContextCacheConfig for context bloat management
- ADK ResumabilityConfig(is_resumable=True) for Human-in-the-Loop confirmation checkpoints
- Layered ADK BasePlugins (Constitution, Security/Self-Eval Guardrails, Model Armor,
  Intent-vs-Outcome Audit + OpenTelemetry Tracing, Async Memory Consolidation)
- Persistent SessionService & MemoryService factory (`create_runner`)
"""

from __future__ import annotations

from typing import Any

from travel_concierge.agents.coordinator import create_root_coordinator_agent
from travel_concierge.config.model_routing import ModelRouter
from travel_concierge.config.settings import AppSettings, get_settings
from travel_concierge.memory.compaction import (
    build_context_cache_config,
    build_events_compaction_config,
)
from travel_concierge.memory.session_store import create_memory_service, create_session_service
from travel_concierge.observability.logging import configure_logging, get_logger
from travel_concierge.observability.tracing import configure_tracing
from travel_concierge.plugins.async_memory_plugin import AsyncMemoryConsolidationPlugin
from travel_concierge.plugins.guardrails_plugin import (
    PolicyAndSecurityGuardrailPlugin,
    build_optional_model_armor_plugin,
)
from travel_concierge.plugins.observability_plugin import ObservabilityAndAuditPlugin
from travel_concierge.prompts.constitution import GLOBAL_CONCIERGE_CONSTITUTION

logger = get_logger(__name__)


def build_concierge_app(settings: AppSettings | None = None) -> Any:
    """Construct the fully configured ADK `App` with compaction, caching, HITL, and plugins."""
    from google.adk.apps import App, ResumabilityConfig
    from google.adk.plugins.global_instruction_plugin import GlobalInstructionPlugin

    active_settings = settings or get_settings()
    configure_logging(active_settings)
    configure_tracing(active_settings)

    model_router = ModelRouter(active_settings)
    coordinator = create_root_coordinator_agent(model_router)

    plugins: list[Any] = [
        GlobalInstructionPlugin(
            global_instruction=GLOBAL_CONCIERGE_CONSTITUTION,
            name="family_concierge_constitution_plugin",
        ),
        PolicyAndSecurityGuardrailPlugin(active_settings),
        ObservabilityAndAuditPlugin(),
        AsyncMemoryConsolidationPlugin(),
    ]
    model_armor_plugin = build_optional_model_armor_plugin(active_settings)
    if model_armor_plugin is not None:
        plugins.append(model_armor_plugin)

    adk_app = App(
        name=active_settings.app_name,
        root_agent=coordinator,
        plugins=plugins,
        events_compaction_config=build_events_compaction_config(active_settings),
        context_cache_config=build_context_cache_config(active_settings),
        resumability_config=ResumabilityConfig(is_resumable=True),
    )
    logger.info(
        "concierge_app_initialized",
        app_name=active_settings.app_name,
        fast_model=active_settings.fast_model,
        reasoning_model=active_settings.reasoning_model,
        calendar_backend=active_settings.calendar_backend,
        session_backend=active_settings.session_backend,
        plugin_count=len(plugins),
    )
    return adk_app


def create_runner(settings: AppSettings | None = None) -> Any:
    """Create a production-ready ADK Runner backed by persistent sessions and memory."""
    from google.adk.runners import Runner

    active_settings = settings or get_settings()
    adk_app = build_concierge_app(active_settings)
    session_service = create_session_service(active_settings)
    memory_service = create_memory_service(active_settings)
    return Runner(
        app=adk_app,
        session_service=session_service,
        memory_service=memory_service,
    )


# Standard ADK discovery exports (`adk web`, `adk run`, `adk eval`).
app = build_concierge_app()
root_agent = app.root_agent
