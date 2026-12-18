"""Sequential 3-stage Family Itinerary Planning Pipeline (ADK SequentialAgent).

Demonstrates multi-agent specialization and strategic Flash/Pro model routing:
1. `destination_research_agent` (Gemini Flash) -> recalls preferences & researches destinations
2. `itinerary_architect_agent` (Gemini Pro)    -> optimizes multi-day schedule & budget breakdown
3. `itinerary_quality_reviewer_agent` (Gemini Flash + strict Pydantic `output_schema`) ->
   audits budget feasibility and kid pacing before returning to the family.
"""

from __future__ import annotations

from google.adk.agents import LlmAgent, SequentialAgent

from travel_concierge.config.model_routing import ModelRouter, TaskCategory
from travel_concierge.prompts.constitution import (
    DESTINATION_RESEARCHER_INSTRUCTION,
    ITINERARY_ARCHITECT_INSTRUCTION,
    ITINERARY_REVIEWER_INSTRUCTION,
)
from travel_concierge.schemas.models import ItineraryReviewOutput
from travel_concierge.tools.itinerary_tools import (
    build_day_by_day_family_itinerary,
    estimate_family_trip_budget,
    recall_family_travel_preferences,
    save_family_travel_preferences,
    search_family_friendly_destinations,
)


def create_itinerary_planning_pipeline(
    model_router: ModelRouter | None = None,
) -> SequentialAgent:
    """Build the 3-stage SequentialAgent for family vacation itinerary planning."""
    router = model_router or ModelRouter()

    research_route = router.route(TaskCategory.DESTINATION_RESEARCH)
    architect_route = router.route(TaskCategory.ITINERARY_ARCHITECT)
    reviewer_route = router.route(TaskCategory.ITINERARY_QUALITY_REVIEW)

    destination_research_agent = LlmAgent(
        name="destination_research_agent",
        model=research_route.model_name,
        description=(
            "Recalls persistent family preferences and researches family-friendly destinations, "
            "seasonality, and kid highlights."
        ),
        instruction=DESTINATION_RESEARCHER_INSTRUCTION,
        tools=[
            recall_family_travel_preferences,
            save_family_travel_preferences,
            search_family_friendly_destinations,
        ],
        output_key="destination_research_notes",
    )

    itinerary_architect_agent = LlmAgent(
        name="itinerary_architect_agent",
        model=architect_route.model_name,
        description=(
            "Designs detailed day-by-day kid-paced itineraries and calculates itemized USD/BRL "
            "family vacation budgets."
        ),
        instruction=ITINERARY_ARCHITECT_INSTRUCTION,
        tools=[
            build_day_by_day_family_itinerary,
            estimate_family_trip_budget,
        ],
        output_key="draft_family_itinerary",
    )

    itinerary_quality_reviewer_agent = LlmAgent(
        name="itinerary_quality_reviewer_agent",
        model=reviewer_route.model_name,
        description=(
            "Audits the drafted family itinerary for budget feasibility, child pacing, and "
            "logistics completeness using a strict JSON output schema."
        ),
        instruction=ITINERARY_REVIEWER_INSTRUCTION,
        output_schema=ItineraryReviewOutput,
        output_key="itinerary_review",
    )

    return SequentialAgent(
        name="itinerary_planning_pipeline",
        description=(
            "End-to-end sequential family itinerary pipeline: researches destinations and "
            "preferences, drafts a day-by-day schedule and budget, and performs a structured "
            "quality review."
        ),
        sub_agents=[
            destination_research_agent,
            itinerary_architect_agent,
            itinerary_quality_reviewer_agent,
        ],
    )
