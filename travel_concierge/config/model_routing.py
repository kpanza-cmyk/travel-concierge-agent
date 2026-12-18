"""Strategic model routing policy mapping agent tasks to cost/latency/reasoning tiers.

Routes low-latency, high-frequency tasks (intent dispatch, lookup synthesis, calendar
operations, summarization, and self-evaluation) to Gemini Flash, while routing complex
multi-constraint optimization (family itinerary design and multi-leg reservation tradeoffs)
to Gemini Pro.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from travel_concierge.config.settings import AppSettings, get_settings


class ModelTier(str, Enum):
    """Supported Gemini inference tiers."""

    FAST = "fast"
    REASONING = "reasoning"


class TaskCategory(str, Enum):
    """Domain task categories used to select the optimal model tier."""

    COORDINATOR_DISPATCH = "coordinator_dispatch"
    DESTINATION_RESEARCH = "destination_research"
    ITINERARY_ARCHITECT = "itinerary_architect"
    ITINERARY_QUALITY_REVIEW = "itinerary_quality_review"
    RESERVATION_OPTIMIZATION = "reservation_optimization"
    CALENDAR_OPERATIONS = "calendar_operations"
    HISTORY_COMPACTION = "history_compaction"
    SELF_EVALUATION = "self_evaluation"


@dataclass(frozen=True)
class ModelRouteDecision:
    """Auditable routing decision returned by ModelRouter."""

    task_category: TaskCategory
    tier: ModelTier
    model_name: str
    rationale: str


_DEFAULT_TIER_BY_TASK: dict[TaskCategory, tuple[ModelTier, str]] = {
    TaskCategory.COORDINATOR_DISPATCH: (
        ModelTier.FAST,
        "Low-latency intent classification and sub-agent delegation benefit from Flash speed.",
    ),
    TaskCategory.DESTINATION_RESEARCH: (
        ModelTier.FAST,
        "Structured tool lookup aggregation and preference recall run efficiently on Flash.",
    ),
    TaskCategory.ITINERARY_ARCHITECT: (
        ModelTier.REASONING,
        "Multi-day family schedule optimization across kids' ages, distances, rest windows, "
        "and budget constraints requires Pro reasoning depth.",
    ),
    TaskCategory.ITINERARY_QUALITY_REVIEW: (
        ModelTier.FAST,
        "Schema-constrained rubric review over a drafted itinerary executes rapidly on Flash.",
    ),
    TaskCategory.RESERVATION_OPTIMIZATION: (
        ModelTier.REASONING,
        "Comparing flight layovers, hotel family-room policies, cancellation penalties, "
        "and HITL confirmation summaries warrants Pro accuracy.",
    ),
    TaskCategory.CALENDAR_OPERATIONS: (
        ModelTier.FAST,
        "Deterministic availability checks and calendar slot synchronization suit Flash.",
    ),
    TaskCategory.HISTORY_COMPACTION: (
        ModelTier.FAST,
        "Background event summarization minimizes token cost and latency using Flash.",
    ),
    TaskCategory.SELF_EVALUATION: (
        ModelTier.FAST,
        "Inline safety and faithfulness guardrail checks require minimal added latency.",
    ),
}


class ModelRouter:
    """Strategic model router selecting Flash vs. Pro models per agent and task complexity."""

    def __init__(self, settings: AppSettings | None = None) -> None:
        self._settings = settings or get_settings()

    def model_for_tier(self, tier: ModelTier) -> str:
        """Return the configured Gemini model identifier for a given tier."""
        if tier == ModelTier.REASONING:
            return self._settings.reasoning_model
        return self._settings.fast_model

    def route(
        self,
        task_category: TaskCategory,
        *,
        num_travelers: int = 2,
        trip_days: int = 5,
        multi_city: bool = False,
    ) -> ModelRouteDecision:
        """Select the optimal Gemini model for a domain task and complexity profile.

        Complexity escalation rule: even fast-tier planning/research tasks escalate to the
        REASONING (Pro) tier when trips span > 10 days, involve >= 6 family members, or
        include multi-city logistics.
        """
        base_tier, rationale = _DEFAULT_TIER_BY_TASK[task_category]

        escalate_for_complexity = (
            task_category
            in {TaskCategory.DESTINATION_RESEARCH, TaskCategory.CALENDAR_OPERATIONS}
            and (multi_city or trip_days > 10 or num_travelers >= 6)
        )
        if escalate_for_complexity:
            return ModelRouteDecision(
                task_category=task_category,
                tier=ModelTier.REASONING,
                model_name=self.model_for_tier(ModelTier.REASONING),
                rationale=(
                    f"Escalated {task_category.value} to Pro tier due to high trip complexity "
                    f"(travelers={num_travelers}, days={trip_days}, multi_city={multi_city})."
                ),
            )

        return ModelRouteDecision(
            task_category=task_category,
            tier=base_tier,
            model_name=self.model_for_tier(base_tier),
            rationale=rationale,
        )

    def routing_table(self) -> dict[str, dict[str, str]]:
        """Expose the complete static routing matrix for documentation and observability."""
        table: dict[str, dict[str, str]] = {}
        for category in TaskCategory:
            decision = self.route(category)
            table[category.value] = {
                "tier": decision.tier.value,
                "model": decision.model_name,
                "rationale": decision.rationale,
            }
        return table
