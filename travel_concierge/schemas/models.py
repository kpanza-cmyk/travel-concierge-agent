"""Strict Pydantic v2 input and output JSON schemas for tool validation and LLM constraints.

Every model uses `ConfigDict(extra="forbid")` so invalid or hallucinated tool arguments
are rejected deterministically and converted into guided recovery instructions.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class StrictBaseModel(BaseModel):
    """Base model forbidding undeclared fields to constrain LLM tool arguments."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


# ------------------------------------------------------------------------------
# Guided Error & Self-Evaluation Schemas
# ------------------------------------------------------------------------------
class ToolErrorResponse(StrictBaseModel):
    """Structured error response providing actionable recovery instructions to the LLM."""

    status: Literal["error"] = "error"
    error_code: str = Field(..., description="Machine-readable error classification.")
    message: str = Field(..., description="Human-readable explanation of what failed.")
    recovery_instructions: str = Field(
        ...,
        description="Explicit step-by-step guidance telling the agent how to recover.",
    )
    suggested_next_tool: str | None = Field(
        default=None,
        description="Optional recommended tool to invoke next to resolve the failure.",
    )
    retryable: bool = Field(
        default=True,
        description="Whether retrying with corrected arguments is expected to succeed.",
    )
    invalid_fields: list[str] = Field(
        default_factory=list,
        description="Argument field names that failed schema or domain validation.",
    )


class SelfEvaluationVerdict(StrictBaseModel):
    """Structured output produced by the inline self-evaluation guardrail."""

    passed: bool = Field(..., description="True when the candidate response meets all policies.")
    score: float = Field(..., ge=0.0, le=1.0, description="Normalized quality/safety score.")
    violations: list[str] = Field(default_factory=list)
    remediation_note: str | None = Field(default=None)


# ------------------------------------------------------------------------------
# Family Preferences & Itinerary Schemas
# ------------------------------------------------------------------------------
class FamilyPreferencesInput(StrictBaseModel):
    """Input schema for saving persistent family vacation preferences."""

    user_id: str = Field(..., min_length=1, max_length=64)
    adults: int = Field(..., ge=1, le=12)
    children_ages: list[int] = Field(default_factory=list, max_length=10)
    home_airport_iata: str = Field(..., pattern=r"^[A-Z]{3}$")
    preferred_pace: Literal["relaxed", "balanced", "active"] = "balanced"
    dietary_restrictions: list[str] = Field(default_factory=list, max_length=10)
    accessibility_needs: list[str] = Field(default_factory=list, max_length=10)
    max_total_budget_usd: float = Field(..., gt=0, le=100_000)
    preferred_language: Literal["pt-BR", "en-US"] = "pt-BR"
    notes: str = Field(default="", max_length=500)

    @field_validator("children_ages")
    @classmethod
    def _validate_child_ages(cls, ages: list[int]) -> list[int]:
        for age in ages:
            if not (0 <= age <= 17):
                raise ValueError(f"Child age '{age}' must be between 0 and 17.")
        return ages


class FamilyPreferencesResponse(StrictBaseModel):
    """Output schema for saved or recalled family travel preferences."""

    status: Literal["ok", "not_found"] = "ok"
    user_id: str
    profile: dict[str, Any] = Field(default_factory=dict)
    recalled_memories: list[dict[str, Any]] = Field(default_factory=list)


class DestinationSearchRequest(StrictBaseModel):
    """Input schema for discovering family-friendly vacation destinations."""

    travel_month: int = Field(..., ge=1, le=12, description="Target travel month (1-12).")
    trip_duration_days: int = Field(..., ge=2, le=30)
    max_budget_usd: float = Field(..., gt=200, le=100_000)
    children_ages: list[int] = Field(default_factory=list, max_length=10)
    interests: list[
        Literal["beach", "theme_parks", "nature", "culture", "food", "snow", "adventure"]
    ] = Field(default_factory=lambda: ["beach", "nature"])
    region_preference: Literal[
        "any", "brazil", "south_america", "north_america", "europe", "asia"
    ] = "any"


class DestinationOption(StrictBaseModel):
    """Structured metadata for a recommended family vacation destination."""

    destination_code: str
    city: str
    country: str
    region: str
    airport_iata: str = Field(..., pattern=r"^[A-Z]{3}$")
    family_friendliness_score: float = Field(..., ge=0.0, le=5.0)
    estimated_daily_cost_family_usd: float = Field(..., gt=0)
    best_months: list[int]
    highlights_for_kids: list[str]
    pacing_tip: str


class DestinationSearchResponse(StrictBaseModel):
    """Output schema for family-friendly destination search."""

    status: Literal["ok"] = "ok"
    matched_count: int
    destinations: list[DestinationOption]


class ItineraryBuildRequest(StrictBaseModel):
    """Input schema for generating a structured day-by-day family vacation itinerary."""

    destination_city: str = Field(..., min_length=2, max_length=80)
    start_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    end_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    adults: int = Field(..., ge=1, le=12)
    children_ages: list[int] = Field(default_factory=list, max_length=10)
    pace: Literal["relaxed", "balanced", "active"] = "balanced"
    interests: list[str] = Field(default_factory=list, max_length=8)
    max_budget_usd: float = Field(..., gt=200, le=100_000)

    @model_validator(mode="after")
    def _validate_date_range(self) -> ItineraryBuildRequest:
        start = date.fromisoformat(self.start_date)
        end = date.fromisoformat(self.end_date)
        if end < start:
            raise ValueError(
                f"end_date ({self.end_date}) cannot precede start_date ({self.start_date})."
            )
        if (end - start).days + 1 > 21:
            raise ValueError("Family itinerary builder supports up to 21 days per trip.")
        return self


class ItineraryDayPlan(StrictBaseModel):
    """Single day schedule block balancing exploration and family rest."""

    day_number: int = Field(..., ge=1)
    date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    theme: str
    morning_activity: str
    lunch_suggestion: str
    afternoon_activity: str
    rest_or_nap_window: str
    dinner_suggestion: str
    estimated_day_cost_usd: float = Field(..., ge=0)


class ItineraryPlanOutput(StrictBaseModel):
    """Output schema for a complete day-by-day family itinerary."""

    status: Literal["ok"] = "ok"
    destination_city: str
    start_date: str
    end_date: str
    total_days: int
    pace: str
    family_size: int
    has_young_children: bool
    daily_plan: list[ItineraryDayPlan]
    estimated_activities_and_meals_usd: float
    family_logistics_notes: list[str]


class ItineraryReviewOutput(StrictBaseModel):
    """Strict output schema enforced on the Itinerary Quality Reviewer sub-agent."""

    approved: bool = Field(..., description="True if the itinerary passes all family-safety checks.")
    overall_score: float = Field(..., ge=0.0, le=10.0)
    budget_feasible: bool = Field(..., description="True if projected costs fit the family cap.")
    kid_pacing_appropriate: bool = Field(
        ..., description="True if rest/nap windows and travel distances suit children's ages."
    )
    risks_or_gaps: list[str] = Field(default_factory=list)
    recommended_adjustments: list[str] = Field(default_factory=list)
    concise_summary: str = Field(..., min_length=10)


class BudgetEstimateRequest(StrictBaseModel):
    """Input schema for transparent family trip budget estimation."""

    destination_city: str = Field(..., min_length=2, max_length=80)
    nights: int = Field(..., ge=1, le=30)
    adults: int = Field(..., ge=1, le=12)
    children_count: int = Field(default=0, ge=0, le=10)
    lodging_tier: Literal["budget", "midrange", "resort"] = "midrange"
    flight_cost_per_person_usd: float = Field(default=450.0, ge=0, le=15_000)
    max_budget_usd: float | None = Field(default=None, gt=0)
    usd_to_brl_rate: float = Field(default=5.20, gt=0, le=20.0)


class BudgetBreakdownOutput(StrictBaseModel):
    """Output schema detailing every family vacation expense line item."""

    status: Literal["ok"] = "ok"
    destination_city: str
    nights: int
    total_travelers: int
    flights_usd: float
    lodging_usd: float
    meals_usd: float
    activities_usd: float
    local_transport_usd: float
    contingency_buffer_usd: float
    total_estimated_usd: float
    total_estimated_brl: float
    within_budget: bool | None = None
    remaining_budget_usd: float | None = None


# ------------------------------------------------------------------------------
# Reservation Schemas (Flights, Hotels, Activities, Cancellations)
# ------------------------------------------------------------------------------
class FlightSearchRequest(StrictBaseModel):
    """Input schema for searching family-friendly flight itineraries."""

    origin_iata: str = Field(..., pattern=r"^[A-Z]{3}$")
    destination_iata: str = Field(..., pattern=r"^[A-Z]{3}$")
    departure_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    return_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    adults: int = Field(..., ge=1, le=12)
    children: int = Field(default=0, ge=0, le=10)
    cabin_class: Literal["economy", "premium_economy", "business"] = "economy"
    direct_only: bool = False
    avoid_red_eye: bool = True

    @model_validator(mode="after")
    def _validate_flight_dates(self) -> FlightSearchRequest:
        if self.origin_iata == self.destination_iata:
            raise ValueError("origin_iata and destination_iata must be different airports.")
        dep = date.fromisoformat(self.departure_date)
        ret = date.fromisoformat(self.return_date)
        if ret < dep:
            raise ValueError(
                f"return_date ({self.return_date}) precedes departure_date ({self.departure_date})."
            )
        return self


class FlightOption(StrictBaseModel):
    """Structured synthetic flight itinerary option."""

    offer_id: str
    airline: str
    flight_number: str
    origin_iata: str
    destination_iata: str
    departure_date: str
    return_date: str
    departure_time_local: str
    arrival_time_local: str
    stops: int
    cabin_class: str
    kid_friendly_timing: bool
    checked_bags_included: int
    price_per_person_usd: float
    total_family_price_usd: float
    refundable: bool


class FlightSearchResponse(StrictBaseModel):
    """Output schema for family flight search."""

    status: Literal["ok"] = "ok"
    total_travelers: int
    options: list[FlightOption]


class FlightBookingRequest(StrictBaseModel):
    """Strict input schema for confirming a synthetic flight reservation (HITL gated)."""

    user_id: str = Field(..., min_length=1, max_length=64)
    offer_id: str = Field(..., min_length=3, max_length=64)
    airline: str = Field(..., min_length=2, max_length=80)
    origin_iata: str = Field(..., pattern=r"^[A-Z]{3}$")
    destination_iata: str = Field(..., pattern=r"^[A-Z]{3}$")
    departure_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    return_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    passenger_count: int = Field(..., ge=1, le=20)
    total_price_usd: float = Field(..., gt=0, le=50_000)
    lead_traveler_alias: str = Field(
        ...,
        min_length=2,
        max_length=80,
        description="Synthetic traveler label (never pass passport numbers or payment card data).",
    )

    @model_validator(mode="after")
    def _validate_dates(self) -> FlightBookingRequest:
        if date.fromisoformat(self.return_date) < date.fromisoformat(self.departure_date):
            raise ValueError("return_date cannot precede departure_date.")
        return self


class HotelSearchRequest(StrictBaseModel):
    """Input schema for searching family-friendly hotels and resorts."""

    city: str = Field(..., min_length=2, max_length=80)
    check_in_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    check_out_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    adults: int = Field(..., ge=1, le=12)
    children: int = Field(default=0, ge=0, le=10)
    max_nightly_rate_usd: float = Field(default=450.0, gt=30, le=10_000)
    require_kids_amenities: bool = True

    @model_validator(mode="after")
    def _validate_stay_dates(self) -> HotelSearchRequest:
        cin = date.fromisoformat(self.check_in_date)
        cout = date.fromisoformat(self.check_out_date)
        if cout <= cin:
            raise ValueError("check_out_date must be strictly after check_in_date.")
        return self


class HotelOption(StrictBaseModel):
    """Structured synthetic family hotel option."""

    hotel_id: str
    hotel_name: str
    city: str
    neighborhood: str
    rating: float = Field(..., ge=1.0, le=5.0)
    room_configuration: str
    nightly_rate_usd: float
    nights: int
    total_stay_price_usd: float
    free_cancellation_until: str
    family_amenities: list[str]


class HotelSearchResponse(StrictBaseModel):
    """Output schema for family hotel search."""

    status: Literal["ok"] = "ok"
    nights: int
    options: list[HotelOption]


class HotelBookingRequest(StrictBaseModel):
    """Strict input schema for confirming a hotel reservation (HITL gated)."""

    user_id: str = Field(..., min_length=1, max_length=64)
    hotel_id: str = Field(..., min_length=3, max_length=64)
    hotel_name: str = Field(..., min_length=2, max_length=120)
    city: str = Field(..., min_length=2, max_length=80)
    check_in_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    check_out_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    guests_count: int = Field(..., ge=1, le=20)
    room_configuration: str = Field(..., min_length=2, max_length=100)
    total_price_usd: float = Field(..., gt=0, le=50_000)

    @model_validator(mode="after")
    def _validate_stay(self) -> HotelBookingRequest:
        if date.fromisoformat(self.check_out_date) <= date.fromisoformat(self.check_in_date):
            raise ValueError("check_out_date must be after check_in_date.")
        return self


class ActivitySearchRequest(StrictBaseModel):
    """Input schema for searching family restaurants, tours, and theme-park tickets."""

    city: str = Field(..., min_length=2, max_length=80)
    category: Literal["dining", "theme_park", "museum", "outdoor", "any"] = "any"
    children_ages: list[int] = Field(default_factory=list, max_length=10)
    max_price_per_person_usd: float = Field(default=150.0, ge=0, le=2000)


class ActivityOrDiningOption(StrictBaseModel):
    """Structured synthetic family activity or dining option."""

    activity_id: str
    name: str
    city: str
    category: str
    min_recommended_age: int
    duration_hours: float
    price_per_person_usd: float
    requires_deposit: bool
    highlights: str


class ActivitySearchResponse(StrictBaseModel):
    """Output schema for family activity and dining search."""

    status: Literal["ok"] = "ok"
    options: list[ActivityOrDiningOption]


class ActivityBookingRequest(StrictBaseModel):
    """Strict input schema for booking a family dining table or tour (HITL gated)."""

    user_id: str = Field(..., min_length=1, max_length=64)
    activity_id: str = Field(..., min_length=3, max_length=64)
    activity_name: str = Field(..., min_length=2, max_length=120)
    city: str = Field(..., min_length=2, max_length=80)
    event_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    time_slot: str = Field(..., pattern=r"^\d{2}:\d{2}$")
    party_size: int = Field(..., ge=1, le=20)
    total_price_usd: float = Field(..., ge=0, le=10_000)
    requires_deposit: bool = False


class ReservationConfirmationResponse(StrictBaseModel):
    """Output schema returned by reservation confirmation tools (including HITL states)."""

    status: Literal["confirmed", "awaiting_human_confirmation", "cancelled_by_user"]
    reservation_id: str | None = None
    confirmation_code: str | None = None
    reservation_type: Literal["flight", "hotel", "activity"]
    provider_name: str
    total_price_usd: float
    message: str
    confirmation_payload: dict[str, Any] = Field(default_factory=dict)


class ReservationCancellationRequest(StrictBaseModel):
    """Input schema for cancelling an active reservation (HITL gated)."""

    user_id: str = Field(..., min_length=1, max_length=64)
    reservation_id: str = Field(..., min_length=3, max_length=64)
    reason: str = Field(default="Family itinerary updated", max_length=200)


class ReservationCancellationResponse(StrictBaseModel):
    """Output schema for reservation cancellation."""

    status: Literal["cancelled", "awaiting_human_confirmation", "cancelled_by_user"]
    reservation_id: str
    confirmation_code: str | None = None
    message: str


class ReservationListResponse(StrictBaseModel):
    """Output schema listing persisted reservations for a family user."""

    status: Literal["ok"] = "ok"
    user_id: str
    count: int
    reservations: list[dict[str, Any]]


# ------------------------------------------------------------------------------
# Hybrid Google Calendar Schemas
# ------------------------------------------------------------------------------
class CalendarAvailabilityRequest(StrictBaseModel):
    """Input schema for checking calendar conflicts across a proposed vacation window."""

    user_id: str = Field(..., min_length=1, max_length=64)
    start_iso: str = Field(..., description="ISO-8601 start timestamp (e.g. 2026-07-10T09:00:00Z).")
    end_iso: str = Field(..., description="ISO-8601 end timestamp (e.g. 2026-07-17T21:00:00Z).")
    calendar_id: str = Field(default="primary", min_length=1, max_length=128)

    @model_validator(mode="after")
    def _validate_iso_range(self) -> CalendarAvailabilityRequest:
        start_dt = datetime.fromisoformat(self.start_iso.replace("Z", "+00:00"))
        end_dt = datetime.fromisoformat(self.end_iso.replace("Z", "+00:00"))
        if end_dt <= start_dt:
            raise ValueError("end_iso must be strictly after start_iso.")
        return self


class CalendarConflictItem(StrictBaseModel):
    """Existing calendar event overlapping with a proposed trip window."""

    event_id: str
    title: str
    start_iso: str
    end_iso: str


class CalendarAvailabilityResponse(StrictBaseModel):
    """Output schema for calendar availability checks."""

    status: Literal["ok"] = "ok"
    backend: Literal["synthetic", "google_calendar"]
    calendar_id: str
    is_available: bool
    conflicts: list[CalendarConflictItem] = Field(default_factory=list)


class CalendarEventInput(StrictBaseModel):
    """Single trip event to sync to the family Google Calendar."""

    title: str = Field(..., min_length=2, max_length=140)
    start_iso: str = Field(..., description="ISO-8601 start timestamp.")
    end_iso: str = Field(..., description="ISO-8601 end timestamp.")
    location: str = Field(default="", max_length=200)
    description: str = Field(default="", max_length=1000)
    attendees: list[str] = Field(default_factory=list, max_length=12)

    @model_validator(mode="after")
    def _validate_event_times(self) -> CalendarEventInput:
        start_dt = datetime.fromisoformat(self.start_iso.replace("Z", "+00:00"))
        end_dt = datetime.fromisoformat(self.end_iso.replace("Z", "+00:00"))
        if end_dt <= start_dt:
            raise ValueError(f"Event '{self.title}' end_iso must be after start_iso.")
        return self


class CalendarScheduleRequest(StrictBaseModel):
    """Input schema for batch-scheduling trip itinerary events to Google Calendar (HITL gated)."""

    user_id: str = Field(..., min_length=1, max_length=64)
    calendar_id: str = Field(default="primary", min_length=1, max_length=128)
    events: list[CalendarEventInput] = Field(..., min_length=1, max_length=25)
    allow_overlap: bool = Field(
        default=False,
        description="If False, overlapping existing events trigger a guided conflict error.",
    )


class CalendarEventRecord(StrictBaseModel):
    """Persisted calendar event metadata."""

    event_id: str
    calendar_id: str
    title: str
    start_iso: str
    end_iso: str
    location: str
    status: str
    html_link: str | None = None


class CalendarScheduleResponse(StrictBaseModel):
    """Output schema for scheduling itinerary items to Google Calendar."""

    status: Literal["scheduled", "awaiting_human_confirmation", "cancelled_by_user"]
    backend: Literal["synthetic", "google_calendar"]
    scheduled_count: int
    events: list[CalendarEventRecord] = Field(default_factory=list)
    message: str


class CalendarDeleteRequest(StrictBaseModel):
    """Input schema for removing a trip event from Google Calendar (HITL gated)."""

    user_id: str = Field(..., min_length=1, max_length=64)
    event_id: str = Field(..., min_length=2, max_length=128)
    calendar_id: str = Field(default="primary", min_length=1, max_length=128)


class CalendarDeleteResponse(StrictBaseModel):
    """Output schema for deleting a calendar event."""

    status: Literal["deleted", "awaiting_human_confirmation", "cancelled_by_user"]
    backend: Literal["synthetic", "google_calendar"]
    event_id: str
    message: str


def get_all_tool_json_schemas() -> dict[str, dict[str, Any]]:
    """Export strict JSON Schemas (Draft 2020-12) for all tool input/output models."""
    models: list[type[StrictBaseModel]] = [
        FamilyPreferencesInput,
        FamilyPreferencesResponse,
        DestinationSearchRequest,
        DestinationSearchResponse,
        ItineraryBuildRequest,
        ItineraryPlanOutput,
        ItineraryReviewOutput,
        BudgetEstimateRequest,
        BudgetBreakdownOutput,
        FlightSearchRequest,
        FlightSearchResponse,
        FlightBookingRequest,
        HotelSearchRequest,
        HotelSearchResponse,
        HotelBookingRequest,
        ActivitySearchRequest,
        ActivitySearchResponse,
        ActivityBookingRequest,
        ReservationConfirmationResponse,
        ReservationCancellationRequest,
        ReservationCancellationResponse,
        CalendarAvailabilityRequest,
        CalendarAvailabilityResponse,
        CalendarScheduleRequest,
        CalendarScheduleResponse,
        CalendarDeleteRequest,
        CalendarDeleteResponse,
        ToolErrorResponse,
    ]
    return {model.__name__: model.model_json_schema() for model in models}
