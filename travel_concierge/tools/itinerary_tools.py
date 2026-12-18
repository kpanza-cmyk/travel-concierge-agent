"""Family itinerary planning, destination discovery, budget estimation, and preference tools.

All tools enforce strict Pydantic v2 input/output schemas, provide comprehensive docstrings,
and return guided recovery errors instead of raising raw exceptions.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from pydantic import ValidationError

from travel_concierge.memory.vector_memory_store import get_family_store
from travel_concierge.schemas.models import (
    BudgetBreakdownOutput,
    BudgetEstimateRequest,
    DestinationOption,
    DestinationSearchRequest,
    DestinationSearchResponse,
    FamilyPreferencesInput,
    FamilyPreferencesResponse,
    ItineraryBuildRequest,
    ItineraryDayPlan,
    ItineraryPlanOutput,
)
from travel_concierge.tools.errors import build_guided_error, validation_error_to_guided_response

_SYNTHETIC_DESTINATIONS: tuple[dict[str, Any], ...] = (
    {
        "destination_code": "FLN-BR",
        "city": "Florianópolis",
        "country": "Brazil",
        "region": "brazil",
        "airport_iata": "FLN",
        "family_friendliness_score": 4.8,
        "estimated_daily_cost_family_usd": 240.0,
        "best_months": [1, 2, 3, 4, 10, 11, 12],
        "interests": ["beach", "nature", "food"],
        "highlights_for_kids": [
            "Calm shallow waters at Jurerê and Daniela beaches",
            "Projeto TAMAR Sea Turtle Conservation Center",
            "Sandboarding at Joaquina Dunes",
        ],
        "pacing_tip": "Group beaches by north vs. south island to avoid summer bridge traffic.",
    },
    {
        "destination_code": "GRV-BR",
        "city": "Gramado",
        "country": "Brazil",
        "region": "brazil",
        "airport_iata": "POA",
        "family_friendliness_score": 4.9,
        "estimated_daily_cost_family_usd": 270.0,
        "best_months": [5, 6, 7, 8, 11, 12],
        "interests": ["theme_parks", "nature", "food", "culture"],
        "highlights_for_kids": [
            "Mini Mundo miniature park",
            "Snowland indoor snow park",
            "Lago Negro pedal boats and Caracol Waterfall",
        ],
        "pacing_tip": "Schedule outdoor parks in the morning when fog clears and dining early.",
    },
    {
        "destination_code": "MCO-US",
        "city": "Orlando",
        "country": "United States",
        "region": "north_america",
        "airport_iata": "MCO",
        "family_friendliness_score": 4.9,
        "estimated_daily_cost_family_usd": 520.0,
        "best_months": [1, 2, 3, 4, 5, 10, 11, 12],
        "interests": ["theme_parks", "adventure", "food"],
        "highlights_for_kids": [
            "Magic Kingdom and EPCOT family attractions",
            "Kennedy Space Center interactive astronaut complex",
            "Resort pool rest afternoons between park days",
        ],
        "pacing_tip": "Alternate 2 park days with 1 resort rest day to prevent child exhaustion.",
    },
    {
        "destination_code": "LIS-PT",
        "city": "Lisbon & Algarve",
        "country": "Portugal",
        "region": "europe",
        "airport_iata": "LIS",
        "family_friendliness_score": 4.8,
        "estimated_daily_cost_family_usd": 360.0,
        "best_months": [4, 5, 6, 7, 8, 9, 10],
        "interests": ["beach", "culture", "food", "nature"],
        "highlights_for_kids": [
            "Oceanário de Lisboa (one of Europe's largest aquariums)",
            "Sintra fairytale palaces and tram ride",
            "Calm golden coves and boat caves in the Algarve",
        ],
        "pacing_tip": "Use baby carriers or lightweight strollers on Lisbon's cobblestone hills.",
    },
    {
        "destination_code": "TYO-JP",
        "city": "Tokyo & Kyoto",
        "country": "Japan",
        "region": "asia",
        "airport_iata": "HND",
        "family_friendliness_score": 4.7,
        "estimated_daily_cost_family_usd": 420.0,
        "best_months": [3, 4, 5, 10, 11],
        "interests": ["culture", "theme_parks", "food"],
        "highlights_for_kids": [
            "teamLab Planets interactive digital art museum",
            "Tokyo DisneySea & Nara friendly deer park",
            "Shinkansen bullet train experience with bento boxes",
        ],
        "pacing_tip": "Book luggage forwarding (Takkyubin) between hotels to travel hands-free.",
    },
    {
        "destination_code": "BRC-AR",
        "city": "Bariloche",
        "country": "Argentina",
        "region": "south_america",
        "airport_iata": "BRC",
        "family_friendliness_score": 4.6,
        "estimated_daily_cost_family_usd": 290.0,
        "best_months": [1, 2, 7, 8, 9, 12],
        "interests": ["snow", "nature", "food", "adventure"],
        "highlights_for_kids": [
            "Cerro Catedral family ski school and sledding",
            "Circuito Chico panoramic lake views",
            "Artisanal chocolate factory workshops",
        ],
        "pacing_tip": "Reserve winter snow gear and kid ski lessons 30+ days ahead in July/August.",
    },
)

_DAILY_ACTIVITY_TEMPLATES: dict[str, list[tuple[str, str, str, str, str]]] = {
    "default": [
        (
            "Arrival & Gentle Neighborhood Exploration",
            "Airport transfer, hotel check-in, and stroll around the nearest family park",
            "Casual family-friendly bistro near hotel with kids' menu",
            "Pool / beachfront unwind and local gelato stop",
            "Early relaxed dinner close to lodging",
        ),
        (
            "Signature Kid-Friendly Attraction",
            "Flagship family attraction with timed morning entry to skip lines",
            "On-site café or shaded picnic area",
            "Interactive science museum or calm boat tour",
            "Regional specialty restaurant with high-chair availability",
        ),
        (
            "Nature, Outdoor Play & Local Culture",
            "Guided family nature walk, aquarium, or calm beach morning",
            "Fresh local market lunch with vegetarian and kid-safe options",
            "Scenic viewpoint or gentle cultural workshop for kids",
            "Cozy family trattoria / grill with outdoor seating",
        ),
        (
            "Flex & Restorative Family Day",
            "Late breakfast and free play / resort kids' club morning",
            "Poolside or waterfront family lunch",
            "Souvenir shopping stroll and local bakery treat",
            "Farewell celebration dinner with panoramic views",
        ),
    ]
}


def save_family_travel_preferences(
    user_id: str,
    adults: int,
    home_airport_iata: str,
    max_total_budget_usd: float,
    children_ages: list[int] | None = None,
    preferred_pace: str = "balanced",
    dietary_restrictions: list[str] | None = None,
    accessibility_needs: list[str] | None = None,
    preferred_language: str = "pt-BR",
    notes: str = "",
) -> dict[str, Any]:
    """Save persistent family vacation preferences to the durable SQLite profile & memory store.

    Use this tool whenever a family shares their household composition, kids' ages, dietary
    constraints, budget ceiling, or travel style so future sessions remember them automatically.
    All text fields are automatically scrubbed for PII before persistence.

    Args:
        user_id: Unique synthetic identifier for the family account (e.g., "family_silva").
        adults: Number of adult travelers (integer between 1 and 12).
        home_airport_iata: Three-letter uppercase IATA departure airport code (e.g., "GRU", "JFK").
        max_total_budget_usd: Overall trip budget cap in USD (positive number <= 100000).
        children_ages: Optional list of children's ages in years (each between 0 and 17).
        preferred_pace: Desired daily rhythm: "relaxed", "balanced", or "active".
        dietary_restrictions: Optional list of dietary needs (e.g., ["vegetarian", "peanut_free"]).
        accessibility_needs: Optional list of mobility needs (e.g., ["stroller_friendly"]).
        preferred_language: Preferred response language: "pt-BR" or "en-US".
        notes: Optional additional non-sensitive family travel preferences (max 500 chars).

    Returns:
        A dict conforming to FamilyPreferencesResponse with status="ok" and the saved
        PII-scrubbed profile, or a ToolErrorResponse dict with recovery instructions.
    """
    try:
        validated = FamilyPreferencesInput.model_validate(
            {
                "user_id": user_id,
                "adults": adults,
                "children_ages": children_ages or [],
                "home_airport_iata": home_airport_iata.upper(),
                "preferred_pace": preferred_pace,
                "dietary_restrictions": dietary_restrictions or [],
                "accessibility_needs": accessibility_needs or [],
                "max_total_budget_usd": max_total_budget_usd,
                "preferred_language": preferred_language,
                "notes": notes,
            }
        )
    except ValidationError as exc:
        return validation_error_to_guided_response(
            exc,
            tool_name="save_family_travel_preferences",
            recovery_hint=(
                "Confirm the 3-letter IATA airport code (e.g., GRU), valid child ages (0-17), "
                "and positive USD budget cap with the user before retrying."
            ),
        )

    store = get_family_store()
    saved_profile = store.upsert_family_profile(
        validated.user_id, validated.model_dump(mode="json")
    )
    summary_fact = (
        f"Family of {validated.adults} adults and {len(validated.children_ages)} children "
        f"(ages {validated.children_ages}), home airport {validated.home_airport_iata}, "
        f"pace {validated.preferred_pace}, budget up to USD {validated.max_total_budget_usd:.0f}, "
        f"dietary {validated.dietary_restrictions or ['none']}."
    )
    store.upsert_semantic_memory(
        user_id=validated.user_id,
        category="family_profile",
        fact_text=summary_fact,
    )
    if validated.notes:
        store.upsert_semantic_memory(
            user_id=validated.user_id,
            category="travel_notes",
            fact_text=validated.notes,
        )

    return FamilyPreferencesResponse(
        status="ok",
        user_id=validated.user_id,
        profile=saved_profile,
        recalled_memories=[],
    ).model_dump(mode="json")


def recall_family_travel_preferences(
    user_id: str,
    query: str = "family vacation preferences budget kids dietary",
    top_k: int = 5,
) -> dict[str, Any]:
    """Retrieve persistent family travel profile and semantically relevant long-term memories.

    Call this tool at the start of vacation planning to avoid asking the family to repeat
    saved household details, allergies, preferred pace, or past destination notes.

    Args:
        user_id: Unique synthetic identifier for the family account (e.g., "family_silva").
        query: Natural-language search query used for vector cosine-similarity memory lookup.
        top_k: Maximum number of semantic memory entries to return (1 to 10).

    Returns:
        A dict conforming to FamilyPreferencesResponse with saved profile and top-k memories,
        or status="not_found" when no prior record exists yet.
    """
    if not user_id or not user_id.strip():
        return build_guided_error(
            error_code="MISSING_USER_ID",
            message="user_id must be a non-empty string.",
            recovery_instructions=(
                "Pass a valid synthetic user_id from session context (for example 'family_default') "
                "and retry recall_family_travel_preferences."
            ),
            suggested_next_tool="recall_family_travel_preferences",
            invalid_fields=["user_id"],
        )

    clamped_k = max(1, min(top_k, 10))
    store = get_family_store()
    profile = store.get_family_profile(user_id.strip())
    memories = store.search_semantic_memories(
        user_id=user_id.strip(), query=query, top_k=clamped_k
    )
    memory_dicts = [
        {
            "memory_id": rec.memory_id,
            "category": rec.category,
            "fact_text": rec.fact_text,
            "relevance_score": rec.score,
        }
        for rec in memories
    ]

    if profile is None and not memory_dicts:
        return FamilyPreferencesResponse(
            status="not_found",
            user_id=user_id.strip(),
            profile={},
            recalled_memories=[],
        ).model_dump(mode="json")

    return FamilyPreferencesResponse(
        status="ok",
        user_id=user_id.strip(),
        profile=profile or {},
        recalled_memories=memory_dicts,
    ).model_dump(mode="json")


def search_family_friendly_destinations(
    travel_month: int,
    trip_duration_days: int,
    max_budget_usd: float,
    children_ages: list[int] | None = None,
    interests: list[str] | None = None,
    region_preference: str = "any",
) -> dict[str, Any]:
    """Discover synthetic family-friendly vacation destinations filtered by month, budget, and interests.

    Evaluates seasonality, estimated family daily spend, and kid suitability across curated
    family vacation destinations in Brazil, South America, North America, Europe, and Asia.

    Args:
        travel_month: Integer month of travel from 1 (January) to 12 (December).
        trip_duration_days: Planned trip length in days (integer between 2 and 30).
        max_budget_usd: Total family budget cap in USD (must exceed 200).
        children_ages: Optional list of children's ages (0-17) to tailor family tips.
        interests: Optional list from ["beach", "theme_parks", "nature", "culture", "food",
            "snow", "adventure"]. Defaults to ["beach", "nature"].
        region_preference: Geographic scope: "any", "brazil", "south_america",
            "north_america", "europe", or "asia".

    Returns:
        A dict conforming to DestinationSearchResponse ranked by family suitability, or a
        ToolErrorResponse dict guiding how to relax constraints if nothing matches.
    """
    try:
        req = DestinationSearchRequest.model_validate(
            {
                "travel_month": travel_month,
                "trip_duration_days": trip_duration_days,
                "max_budget_usd": max_budget_usd,
                "children_ages": children_ages or [],
                "interests": interests or ["beach", "nature"],
                "region_preference": region_preference.lower(),
            }
        )
    except ValidationError as exc:
        return validation_error_to_guided_response(
            exc,
            tool_name="search_family_friendly_destinations",
            recovery_hint=(
                "Ensure travel_month is 1-12, trip_duration_days is 2-30, and interests use "
                "supported labels (beach, theme_parks, nature, culture, food, snow, adventure)."
            ),
        )

    matches: list[tuple[float, DestinationOption]] = []
    for item in _SYNTHETIC_DESTINATIONS:
        if req.region_preference != "any" and item["region"] != req.region_preference:
            continue
        estimated_trip_cost = item["estimated_daily_cost_family_usd"] * req.trip_duration_days
        if estimated_trip_cost > req.max_budget_usd * 1.15:
            continue

        interest_overlap = len(set(req.interests) & set(item["interests"]))
        season_bonus = 1.0 if req.travel_month in item["best_months"] else 0.0
        rank_score = item["family_friendliness_score"] + interest_overlap * 0.5 + season_bonus

        matches.append(
            (
                rank_score,
                DestinationOption(
                    destination_code=item["destination_code"],
                    city=item["city"],
                    country=item["country"],
                    region=item["region"],
                    airport_iata=item["airport_iata"],
                    family_friendliness_score=item["family_friendliness_score"],
                    estimated_daily_cost_family_usd=item["estimated_daily_cost_family_usd"],
                    best_months=item["best_months"],
                    highlights_for_kids=item["highlights_for_kids"],
                    pacing_tip=item["pacing_tip"],
                ),
            )
        )

    if not matches:
        return build_guided_error(
            error_code="NO_DESTINATIONS_MATCHED",
            message=(
                f"No family destinations matched region='{req.region_preference}' within "
                f"USD {req.max_budget_usd:.0f} for {req.trip_duration_days} days."
            ),
            recovery_instructions=(
                "Ask the user whether they can widen region_preference to 'any', shorten "
                "trip_duration_days, or increase max_budget_usd, then retry "
                "search_family_friendly_destinations."
            ),
            suggested_next_tool="search_family_friendly_destinations",
            retryable=True,
        )

    matches.sort(key=lambda pair: pair[0], reverse=True)
    destinations = [opt for _, opt in matches]
    return DestinationSearchResponse(
        status="ok",
        matched_count=len(destinations),
        destinations=destinations,
    ).model_dump(mode="json")


def build_day_by_day_family_itinerary(
    destination_city: str,
    start_date: str,
    end_date: str,
    adults: int,
    max_budget_usd: float,
    children_ages: list[int] | None = None,
    pace: str = "balanced",
    interests: list[str] | None = None,
) -> dict[str, Any]:
    """Generate a structured, kid-paced day-by-day family vacation itinerary.

    Automatically inserts midday nap/rest windows when children under 7 are present, scales
    daily activity estimates to household size, and provides family logistics guidance.

    Args:
        destination_city: Target vacation city name (e.g., "Florianópolis", "Orlando", "Lisbon").
        start_date: Trip start date in strict ISO format YYYY-MM-DD.
        end_date: Trip end date in strict ISO format YYYY-MM-DD (must be >= start_date).
        adults: Number of adult travelers (1-12).
        max_budget_usd: Total budget cap in USD used to calibrate daily meal/activity targets.
        children_ages: Optional list of children's ages (0-17) to adapt pacing and rest windows.
        pace: Daily activity rhythm: "relaxed", "balanced", or "active".
        interests: Optional list of family interests (e.g., ["beach", "food", "museums"]).

    Returns:
        A dict conforming to ItineraryPlanOutput with day-by-day plans and logistics notes,
        or a ToolErrorResponse dict if dates or constraints are invalid.
    """
    try:
        req = ItineraryBuildRequest.model_validate(
            {
                "destination_city": destination_city,
                "start_date": start_date,
                "end_date": end_date,
                "adults": adults,
                "children_ages": children_ages or [],
                "pace": pace,
                "interests": interests or [],
                "max_budget_usd": max_budget_usd,
            }
        )
    except ValidationError as exc:
        return validation_error_to_guided_response(
            exc,
            tool_name="build_day_by_day_family_itinerary",
            recovery_hint=(
                "Verify start_date and end_date use YYYY-MM-DD with end_date >= start_date "
                "and duration <= 21 days, then retry build_day_by_day_family_itinerary."
            ),
        )

    start_dt = date.fromisoformat(req.start_date)
    end_dt = date.fromisoformat(req.end_date)
    total_days = (end_dt - start_dt).days + 1
    family_size = req.adults + len(req.children_ages)
    has_young_kids = any(age <= 6 for age in req.children_ages)

    pace_multiplier = {"relaxed": 0.85, "balanced": 1.0, "active": 1.2}[req.pace]
    base_day_cost = round((55.0 * req.adults + 32.0 * len(req.children_ages)) * pace_multiplier, 2)
    templates = _DAILY_ACTIVITY_TEMPLATES["default"]

    daily_plans: list[ItineraryDayPlan] = []
    for idx in range(total_days):
        current_date = (start_dt + timedelta(days=idx)).isoformat()
        theme, morning, lunch, afternoon, dinner = templates[idx % len(templates)]
        if idx == total_days - 1 and total_days > 1:
            theme = "Wrap-up, Souvenirs & Smooth Departure"
            afternoon = "Airport transfer buffer (arrive 2.5h before departure with kids)"

        rest_window = (
            "13:30-15:30 Mandatory hotel nap / quiet pool break for young children"
            if has_young_kids
            else "14:00-15:00 Optional café / shaded recharge break"
        )
        interest_note = (
            f" (tailored to {', '.join(req.interests[:2])})" if req.interests else ""
        )
        daily_plans.append(
            ItineraryDayPlan(
                day_number=idx + 1,
                date=current_date,
                theme=f"{req.destination_city}: {theme}",
                morning_activity=f"{morning} in {req.destination_city}{interest_note}",
                lunch_suggestion=lunch,
                afternoon_activity=afternoon,
                rest_or_nap_window=rest_window,
                dinner_suggestion=dinner,
                estimated_day_cost_usd=base_day_cost,
            )
        )

    logistics_notes = [
        f"Planned for {family_size} travelers ({req.adults} adults, {len(req.children_ages)} children).",
        "Keep 45-minute buffer before all timed attraction entries and airport transfers.",
    ]
    if has_young_kids:
        logistics_notes.append(
            "Young children detected (<= 6 yrs): midday rest windows and stroller-friendly routes prioritized."
        )

    total_daily_spend = round(sum(day.estimated_day_cost_usd for day in daily_plans), 2)
    return ItineraryPlanOutput(
        status="ok",
        destination_city=req.destination_city,
        start_date=req.start_date,
        end_date=req.end_date,
        total_days=total_days,
        pace=req.pace,
        family_size=family_size,
        has_young_children=has_young_kids,
        daily_plan=daily_plans,
        estimated_activities_and_meals_usd=total_daily_spend,
        family_logistics_notes=logistics_notes,
    ).model_dump(mode="json")


def estimate_family_trip_budget(
    destination_city: str,
    nights: int,
    adults: int,
    children_count: int = 0,
    lodging_tier: str = "midrange",
    flight_cost_per_person_usd: float = 450.0,
    max_budget_usd: float | None = None,
    usd_to_brl_rate: float = 5.20,
) -> dict[str, Any]:
    """Calculate a transparent, itemized family trip budget in both USD and BRL.

    Includes flights, family lodging, daily meals, kid-friendly activities, local transfers,
    and a 12% family contingency reserve, checking feasibility against `max_budget_usd`.

    Args:
        destination_city: Target vacation city name.
        nights: Number of hotel nights (integer between 1 and 30).
        adults: Number of adult travelers (1-12).
        children_count: Number of children traveling (0-10).
        lodging_tier: Accommodation tier: "budget", "midrange", or "resort".
        flight_cost_per_person_usd: Estimated round-trip airfare per person in USD.
        max_budget_usd: Optional family budget cap in USD for feasibility verification.
        usd_to_brl_rate: Exchange rate used to compute indicative BRL totals (default 5.20).

    Returns:
        A dict conforming to BudgetBreakdownOutput with itemized costs and budget status,
        or a ToolErrorResponse dict if input arguments are invalid.
    """
    try:
        req = BudgetEstimateRequest.model_validate(
            {
                "destination_city": destination_city,
                "nights": nights,
                "adults": adults,
                "children_count": children_count,
                "lodging_tier": lodging_tier,
                "flight_cost_per_person_usd": flight_cost_per_person_usd,
                "max_budget_usd": max_budget_usd,
                "usd_to_brl_rate": usd_to_brl_rate,
            }
        )
    except ValidationError as exc:
        return validation_error_to_guided_response(
            exc,
            tool_name="estimate_family_trip_budget",
            recovery_hint=(
                "Provide valid nights (1-30), lodging_tier ('budget', 'midrange', or 'resort'), "
                "and non-negative airfare before retrying estimate_family_trip_budget."
            ),
        )

    total_travelers = req.adults + req.children_count
    nightly_rates = {"budget": 145.0, "midrange": 265.0, "resort": 430.0}
    rooms_needed = max(1, (total_travelers + 3) // 4)

    flights_usd = round(req.flight_cost_per_person_usd * total_travelers, 2)
    lodging_usd = round(nightly_rates[req.lodging_tier] * rooms_needed * req.nights, 2)
    days = req.nights + 1
    meals_usd = round((48.0 * req.adults + 24.0 * req.children_count) * days, 2)
    activities_usd = round((35.0 * req.adults + 25.0 * req.children_count) * days, 2)
    local_transport_usd = round(40.0 * days, 2)

    subtotal = flights_usd + lodging_usd + meals_usd + activities_usd + local_transport_usd
    contingency_buffer_usd = round(subtotal * 0.12, 2)
    total_usd = round(subtotal + contingency_buffer_usd, 2)
    total_brl = round(total_usd * req.usd_to_brl_rate, 2)

    within_budget: bool | None = None
    remaining: float | None = None
    if req.max_budget_usd is not None:
        remaining = round(req.max_budget_usd - total_usd, 2)
        within_budget = remaining >= 0

    return BudgetBreakdownOutput(
        status="ok",
        destination_city=req.destination_city,
        nights=req.nights,
        total_travelers=total_travelers,
        flights_usd=flights_usd,
        lodging_usd=lodging_usd,
        meals_usd=meals_usd,
        activities_usd=activities_usd,
        local_transport_usd=local_transport_usd,
        contingency_buffer_usd=contingency_buffer_usd,
        total_estimated_usd=total_usd,
        total_estimated_brl=total_brl,
        within_budget=within_budget,
        remaining_budget_usd=remaining,
    ).model_dump(mode="json")
