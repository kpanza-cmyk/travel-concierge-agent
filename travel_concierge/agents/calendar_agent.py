"""Calendar Concierge Agent managing hybrid Google Calendar availability & HITL sync."""

from __future__ import annotations

from google.adk.agents import LlmAgent

from travel_concierge.config.model_routing import ModelRouter, TaskCategory
from travel_concierge.prompts.constitution import CALENDAR_CONCIERGE_INSTRUCTION
from travel_concierge.tools import build_calendar_toolset


def create_calendar_concierge_agent(
    model_router: ModelRouter | None = None,
) -> LlmAgent:
    """Build the Calendar Concierge LlmAgent routed to the Gemini Flash tier."""
    router = model_router or ModelRouter()
    route = router.route(TaskCategory.CALENDAR_OPERATIONS)

    return LlmAgent(
        name="calendar_concierge_agent",
        model=route.model_name,
        description=(
            "Checks family calendar availability for conflicts, lists scheduled vacation events, "
            "and syncs or removes itinerary events on Google Calendar (synthetic or live API) "
            "with explicit human-in-the-loop confirmation."
        ),
        instruction=CALENDAR_CONCIERGE_INSTRUCTION,
        tools=build_calendar_toolset(),
    )
