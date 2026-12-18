"""Tests verifying Category 3 (Orchestration & Logic): Multi-agent patterns & model routing."""

from __future__ import annotations

import importlib.util

import pytest

from travel_concierge.config.model_routing import ModelRouter, ModelTier, TaskCategory
from travel_concierge.config.settings import AppSettings


def test_strategic_model_routing_assigns_flash_and_pro_tiers():
    settings = AppSettings(fast_model="gemini-2.5-flash", reasoning_model="gemini-2.5-pro")
    router = ModelRouter(settings)

    assert router.route(TaskCategory.COORDINATOR_DISPATCH).tier == ModelTier.FAST
    assert router.route(TaskCategory.COORDINATOR_DISPATCH).model_name == "gemini-2.5-flash"

    assert router.route(TaskCategory.CALENDAR_OPERATIONS).tier == ModelTier.FAST
    assert router.route(TaskCategory.ITINERARY_QUALITY_REVIEW).tier == ModelTier.FAST

    assert router.route(TaskCategory.ITINERARY_ARCHITECT).tier == ModelTier.REASONING
    assert router.route(TaskCategory.ITINERARY_ARCHITECT).model_name == "gemini-2.5-pro"

    assert router.route(TaskCategory.RESERVATION_OPTIMIZATION).tier == ModelTier.REASONING

    # Dynamic complexity escalation for large/multi-city family trips
    escalated = router.route(
        TaskCategory.DESTINATION_RESEARCH, num_travelers=7, trip_days=14, multi_city=True
    )
    assert escalated.tier == ModelTier.REASONING
    assert "Escalated" in escalated.rationale

    table = router.routing_table()
    assert len(table) == len(TaskCategory)


@pytest.mark.skipif(
    importlib.util.find_spec("google.adk") is None,
    reason="google-adk not installed in current interpreter",
)
def test_adk_multi_agent_hierarchy_and_app_configuration():
    from google.adk.agents import LlmAgent, SequentialAgent

    from travel_concierge.agent import build_concierge_app
    from travel_concierge.schemas.models import ItineraryReviewOutput

    adk_app = build_concierge_app(AppSettings(session_backend="in_memory"))
    root = adk_app.root_agent
    assert isinstance(root, LlmAgent)
    assert root.name == "family_travel_concierge"
    assert root.model == "gemini-2.5-flash"

    sub_by_name = {agent.name: agent for agent in root.sub_agents}
    assert set(sub_by_name.keys()) == {
        "itinerary_planning_pipeline",
        "reservation_specialist_agent",
        "calendar_concierge_agent",
    }

    pipeline = sub_by_name["itinerary_planning_pipeline"]
    assert isinstance(pipeline, SequentialAgent)
    stage_names = [s.name for s in pipeline.sub_agents]
    assert stage_names == [
        "destination_research_agent",
        "itinerary_architect_agent",
        "itinerary_quality_reviewer_agent",
    ]
    assert pipeline.sub_agents[0].model == "gemini-2.5-flash"
    assert pipeline.sub_agents[1].model == "gemini-2.5-pro"
    assert pipeline.sub_agents[2].model == "gemini-2.5-flash"
    assert pipeline.sub_agents[2].output_schema is ItineraryReviewOutput

    assert sub_by_name["reservation_specialist_agent"].model == "gemini-2.5-pro"
    assert sub_by_name["calendar_concierge_agent"].model == "gemini-2.5-flash"

    # App-level compaction, context caching, HITL resumability, and plugins
    assert adk_app.events_compaction_config is not None
    assert adk_app.context_cache_config is not None
    assert adk_app.resumability_config is not None
    assert adk_app.resumability_config.is_resumable is True
    assert len(adk_app.plugins) >= 4
