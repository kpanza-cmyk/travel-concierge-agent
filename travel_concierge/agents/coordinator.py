"""Root Coordinator Agent orchestrating specialized travel, booking, and calendar agents."""

from __future__ import annotations

from google.adk.agents import LlmAgent

from travel_concierge.agents.calendar_agent import create_calendar_concierge_agent
from travel_concierge.agents.itinerary_pipeline import create_itinerary_planning_pipeline
from travel_concierge.agents.reservation_agent import create_reservation_specialist_agent
from travel_concierge.config.model_routing import ModelRouter, TaskCategory
from travel_concierge.prompts.constitution import COORDINATOR_INSTRUCTION
from travel_concierge.tools.itinerary_tools import (
    recall_family_travel_preferences,
    save_family_travel_preferences,
)


def create_root_coordinator_agent(
    model_router: ModelRouter | None = None,
) -> LlmAgent:
    """Build the root Coordinator LlmAgent delegating across specialized ADK sub-agents."""
    router = model_router or ModelRouter()
    dispatch_route = router.route(TaskCategory.COORDINATOR_DISPATCH)

    itinerary_pipeline = create_itinerary_planning_pipeline(router)
    reservation_agent = create_reservation_specialist_agent(router)
    calendar_agent = create_calendar_concierge_agent(router)

    return LlmAgent(
        name="family_travel_concierge",
        model=dispatch_route.model_name,
        description=(
            "Bilingual (PT-BR / EN-US) Family Travel Concierge coordinator managing itinerary "
            "planning, human-confirmed reservations, and Google Calendar synchronization."
        ),
        instruction=COORDINATOR_INSTRUCTION,
        tools=[
            recall_family_travel_preferences,
            save_family_travel_preferences,
        ],
        sub_agents=[
            itinerary_pipeline,
            reservation_agent,
            calendar_agent,
        ],
    )
