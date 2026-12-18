"""Reservation Specialist Agent handling family flights, hotels, and activities with HITL."""

from __future__ import annotations

from google.adk.agents import LlmAgent

from travel_concierge.config.model_routing import ModelRouter, TaskCategory
from travel_concierge.prompts.constitution import RESERVATION_SPECIALIST_INSTRUCTION
from travel_concierge.tools import build_reservation_toolset


def create_reservation_specialist_agent(
    model_router: ModelRouter | None = None,
) -> LlmAgent:
    """Build the Reservation Specialist LlmAgent routed to the Gemini Pro reasoning tier."""
    router = model_router or ModelRouter()
    route = router.route(TaskCategory.RESERVATION_OPTIMIZATION)

    return LlmAgent(
        name="reservation_specialist_agent",
        model=route.model_name,
        description=(
            "Searches, compares, confirms, lists, and cancels family flights, hotels, "
            "restaurants, and kid-friendly activities with mandatory human-in-the-loop "
            "confirmation before any booking or cancellation."
        ),
        instruction=RESERVATION_SPECIALIST_INSTRUCTION,
        tools=build_reservation_toolset(),
    )
