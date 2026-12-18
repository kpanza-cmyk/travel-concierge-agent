"""Synthetic family travel search & Human-in-the-Loop (HITL) reservation tools.

High-stakes booking and cancellation tools enforce explicit human confirmation via BOTH:
1. ADK's `FunctionTool(..., require_confirmation=...)` gate
2. Explicit `tool_context.request_confirmation(hint=..., payload=...)` / `tool_confirmation`
   checks inside each tool function, persisting confirmed bookings to SQLite.
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from typing import Any

from pydantic import ValidationError

from travel_concierge.memory.vector_memory_store import get_family_store
from travel_concierge.observability.logging import get_logger
from travel_concierge.schemas.models import (
    ActivityBookingRequest,
    ActivityOrDiningOption,
    ActivitySearchRequest,
    ActivitySearchResponse,
    FlightBookingRequest,
    FlightOption,
    FlightSearchRequest,
    FlightSearchResponse,
    HotelBookingRequest,
    HotelOption,
    HotelSearchRequest,
    HotelSearchResponse,
    ReservationCancellationRequest,
    ReservationCancellationResponse,
    ReservationConfirmationResponse,
    ReservationListResponse,
)
from travel_concierge.tools.errors import build_guided_error, validation_error_to_guided_response

logger = get_logger(__name__)


def _check_human_confirmation(
    *,
    tool_context: Any | None,
    hint: str,
    payload: dict[str, Any],
) -> tuple[bool, str]:
    """Evaluate ADK ToolConfirmation state and pause for approval when unconfirmed.

    Returns:
        (is_approved, state) where state is one of:
        - "confirmed": human explicitly approved execution.
        - "awaiting_human_confirmation": paused; confirmation request emitted to client.
        - "cancelled_by_user": human explicitly rejected execution.
    """
    confirmation = getattr(tool_context, "tool_confirmation", None) if tool_context else None
    if confirmation is None:
        if tool_context is not None and hasattr(tool_context, "request_confirmation"):
            try:
                tool_context.request_confirmation(hint=hint, payload=payload)
            except ValueError:
                # Occurs only when called outside an ADK function_call_id runtime (e.g. direct unit call).
                logger.info("hitl_confirmation_requested_standalone", hint=hint)
        return False, "awaiting_human_confirmation"

    if getattr(confirmation, "confirmed", False):
        return True, "confirmed"
    return False, "cancelled_by_user"


def search_family_flight_options(
    origin_iata: str,
    destination_iata: str,
    departure_date: str,
    return_date: str,
    adults: int,
    children: int = 0,
    cabin_class: str = "economy",
    direct_only: bool = False,
    avoid_red_eye: bool = True,
) -> dict[str, Any]:
    """Search realistic synthetic family-friendly round-trip flight offers.

    Filters out red-eye overnight flights when `avoid_red_eye=True` and computes exact
    total family pricing including checked baggage allowance.

    Args:
        origin_iata: 3-letter uppercase departure IATA code (e.g., "GRU", "GIG", "JFK").
        destination_iata: 3-letter uppercase arrival IATA code (e.g., "FLN", "MCO", "LIS").
        departure_date: Outbound flight date in ISO YYYY-MM-DD format.
        return_date: Return flight date in ISO YYYY-MM-DD format (must be >= departure_date).
        adults: Number of adult passengers (1-12).
        children: Number of child passengers (0-10).
        cabin_class: Cabin tier: "economy", "premium_economy", or "business".
        direct_only: If True, returns only nonstop family flights.
        avoid_red_eye: If True, prioritizes daytime departure windows suitable for kids.

    Returns:
        A dict conforming to FlightSearchResponse with ranked flight options, or a
        ToolErrorResponse dict with guided recovery instructions.
    """
    try:
        req = FlightSearchRequest.model_validate(
            {
                "origin_iata": origin_iata.upper(),
                "destination_iata": destination_iata.upper(),
                "departure_date": departure_date,
                "return_date": return_date,
                "adults": adults,
                "children": children,
                "cabin_class": cabin_class,
                "direct_only": direct_only,
                "avoid_red_eye": avoid_red_eye,
            }
        )
    except ValidationError as exc:
        return validation_error_to_guided_response(
            exc,
            tool_name="search_family_flight_options",
            recovery_hint=(
                "Ensure origin_iata and destination_iata are distinct 3-letter IATA codes and "
                "return_date is on or after departure_date (YYYY-MM-DD), then retry."
            ),
        )

    total_travelers = req.adults + req.children
    cabin_mult = {"economy": 1.0, "premium_economy": 1.45, "business": 2.6}[req.cabin_class]
    is_domestic_br = req.origin_iata in {"GRU", "CGH", "GIG", "BSB", "CNF"} and req.destination_iata in {
        "FLN",
        "POA",
        "REC",
        "SSA",
        "NAT",
        "MCZ",
    }
    base_pp = (210.0 if is_domestic_br else 680.0) * cabin_mult

    candidates = [
        FlightOption(
            offer_id=f"FLT-{req.origin_iata}-{req.destination_iata}-01",
            airline="SolAir Family Airways (Synthetic)",
            flight_number="SA402",
            origin_iata=req.origin_iata,
            destination_iata=req.destination_iata,
            departure_date=req.departure_date,
            return_date=req.return_date,
            departure_time_local="09:15",
            arrival_time_local="12:40",
            stops=0,
            cabin_class=req.cabin_class,
            kid_friendly_timing=True,
            checked_bags_included=1,
            price_per_person_usd=round(base_pp * 1.08, 2),
            total_family_price_usd=round(base_pp * 1.08 * total_travelers, 2),
            refundable=True,
        ),
        FlightOption(
            offer_id=f"FLT-{req.origin_iata}-{req.destination_iata}-02",
            airline="Horizon Wings (Synthetic)",
            flight_number="HW815",
            origin_iata=req.origin_iata,
            destination_iata=req.destination_iata,
            departure_date=req.departure_date,
            return_date=req.return_date,
            departure_time_local="13:30",
            arrival_time_local="18:55",
            stops=1,
            cabin_class=req.cabin_class,
            kid_friendly_timing=True,
            checked_bags_included=1,
            price_per_person_usd=round(base_pp * 0.89, 2),
            total_family_price_usd=round(base_pp * 0.89 * total_travelers, 2),
            refundable=False,
        ),
        FlightOption(
            offer_id=f"FLT-{req.origin_iata}-{req.destination_iata}-03",
            airline="NightOwl Express (Synthetic)",
            flight_number="NO990",
            origin_iata=req.origin_iata,
            destination_iata=req.destination_iata,
            departure_date=req.departure_date,
            return_date=req.return_date,
            departure_time_local="23:45",
            arrival_time_local="06:10",
            stops=0,
            cabin_class=req.cabin_class,
            kid_friendly_timing=False,
            checked_bags_included=0,
            price_per_person_usd=round(base_pp * 0.78, 2),
            total_family_price_usd=round(base_pp * 0.78 * total_travelers, 2),
            refundable=False,
        ),
    ]

    filtered = [
        opt
        for opt in candidates
        if (not req.direct_only or opt.stops == 0)
        and (not req.avoid_red_eye or opt.kid_friendly_timing)
    ]
    return FlightSearchResponse(
        status="ok", total_travelers=total_travelers, options=filtered
    ).model_dump(mode="json")


def search_family_hotel_options(
    city: str,
    check_in_date: str,
    check_out_date: str,
    adults: int,
    children: int = 0,
    max_nightly_rate_usd: float = 450.0,
    require_kids_amenities: bool = True,
) -> dict[str, Any]:
    """Search synthetic family-friendly hotels and resorts with room configuration details.

    Prioritizes family suites, cribs/connecting rooms, pools, breakfast, and flexible
    cancellation deadlines tailored to traveling with children.

    Args:
        city: Destination city name (e.g., "Florianópolis", "Orlando", "Lisbon").
        check_in_date: Check-in date in ISO YYYY-MM-DD format.
        check_out_date: Check-out date in ISO YYYY-MM-DD format (strictly after check-in).
        adults: Number of adult guests (1-12).
        children: Number of child guests (0-10).
        max_nightly_rate_usd: Maximum acceptable nightly rate in USD (> 30).
        require_kids_amenities: If True, filters for hotels with kids' club or family pool.

    Returns:
        A dict conforming to HotelSearchResponse with matching hotels, or a ToolErrorResponse
        dict explaining how to adjust nightly budget if no properties match.
    """
    try:
        req = HotelSearchRequest.model_validate(
            {
                "city": city,
                "check_in_date": check_in_date,
                "check_out_date": check_out_date,
                "adults": adults,
                "children": children,
                "max_nightly_rate_usd": max_nightly_rate_usd,
                "require_kids_amenities": require_kids_amenities,
            }
        )
    except ValidationError as exc:
        return validation_error_to_guided_response(
            exc,
            tool_name="search_family_hotel_options",
            recovery_hint=(
                "Confirm check_in_date and check_out_date (YYYY-MM-DD, check_out > check_in) "
                "and a positive max_nightly_rate_usd, then retry search_family_hotel_options."
            ),
        )

    cin = date.fromisoformat(req.check_in_date)
    cout = date.fromisoformat(req.check_out_date)
    nights = (cout - cin).days
    free_cancel = (cin - timedelta(days=5)).isoformat()
    city_slug = req.city[:3].upper()
    room_cfg = (
        "Family 2-Room Connecting Suite (1 King + 2 Twins)"
        if req.children > 0
        else "Deluxe King Suite"
    )

    catalog = [
        HotelOption(
            hotel_id=f"HTL-{city_slug}-RESORT01",
            hotel_name=f"{req.city} Sunbeam Family Resort (Synthetic)",
            city=req.city,
            neighborhood="Waterfront / Family District",
            rating=4.8,
            room_configuration=room_cfg,
            nightly_rate_usd=285.0,
            nights=nights,
            total_stay_price_usd=round(285.0 * nights, 2),
            free_cancellation_until=free_cancel,
            family_amenities=[
                "Heated kids' pool",
                "Supervised kids' club",
                "Complimentary family breakfast",
                "Free crib / stroller rental",
            ],
        ),
        HotelOption(
            hotel_id=f"HTL-{city_slug}-SUITES02",
            hotel_name=f"{req.city} Jardim Family Suites (Synthetic)",
            city=req.city,
            neighborhood="Central Parkside",
            rating=4.6,
            room_configuration=room_cfg,
            nightly_rate_usd=195.0,
            nights=nights,
            total_stay_price_usd=round(195.0 * nights, 2),
            free_cancellation_until=free_cancel,
            family_amenities=[
                "In-room kitchenette",
                "Complimentary breakfast",
                "Play area",
            ],
        ),
        HotelOption(
            hotel_id=f"HTL-{city_slug}-GRAND03",
            hotel_name=f"Grand {req.city} Oceanfront Sanctuary (Synthetic)",
            city=req.city,
            neighborhood="Resort Bay",
            rating=4.9,
            room_configuration="2-Bedroom Panoramic Family Villa",
            nightly_rate_usd=420.0,
            nights=nights,
            total_stay_price_usd=round(420.0 * nights, 2),
            free_cancellation_until=free_cancel,
            family_amenities=[
                "Kids' splash park",
                "Babysitting service",
                "All-day family dining",
                "Airport family van transfer",
            ],
        ),
    ]

    filtered = [h for h in catalog if h.nightly_rate_usd <= req.max_nightly_rate_usd]
    if not filtered:
        return build_guided_error(
            error_code="NO_FAMILY_HOTELS_IN_BUDGET",
            message=(
                f"No synthetic family hotels in '{req.city}' were found at or below "
                f"USD {req.max_nightly_rate_usd:.2f}/night."
            ),
            recovery_instructions=(
                "Inform the user that family suites in this city start around USD 195/night. "
                "Ask whether they would like to raise max_nightly_rate_usd or consider another city, "
                "then retry search_family_hotel_options."
            ),
            suggested_next_tool="search_family_hotel_options",
            retryable=True,
        )

    return HotelSearchResponse(status="ok", nights=nights, options=filtered).model_dump(mode="json")


def search_family_dining_and_activities(
    city: str,
    category: str = "any",
    children_ages: list[int] | None = None,
    max_price_per_person_usd: float = 150.0,
) -> dict[str, Any]:
    """Search synthetic kid-friendly restaurants, museums, outdoor tours, and theme parks.

    Args:
        city: Destination city name.
        category: Activity filter: "dining", "theme_park", "museum", "outdoor", or "any".
        children_ages: Optional list of children's ages (0-17) to ensure age appropriateness.
        max_price_per_person_usd: Maximum per-person ticket or meal estimate in USD.

    Returns:
        A dict conforming to ActivitySearchResponse with matching options, or a
        ToolErrorResponse dict with recovery guidance.
    """
    try:
        req = ActivitySearchRequest.model_validate(
            {
                "city": city,
                "category": category,
                "children_ages": children_ages or [],
                "max_price_per_person_usd": max_price_per_person_usd,
            }
        )
    except ValidationError as exc:
        return validation_error_to_guided_response(
            exc,
            tool_name="search_family_dining_and_activities",
            recovery_hint=(
                "Use a supported category ('dining', 'theme_park', 'museum', 'outdoor', 'any') "
                "and non-negative max_price_per_person_usd, then retry."
            ),
        )

    slug = req.city[:3].upper()
    youngest = min(req.children_ages) if req.children_ages else 10
    catalog = [
        ActivityOrDiningOption(
            activity_id=f"ACT-{slug}-AQUA01",
            name=f"{req.city} Interactive Marine & Science Park (Synthetic)",
            city=req.city,
            category="museum",
            min_recommended_age=2,
            duration_hours=3.0,
            price_per_person_usd=38.0,
            requires_deposit=True,
            highlights="Hands-on touch pools, stroller ramps, shaded family café.",
        ),
        ActivityOrDiningOption(
            activity_id=f"ACT-{slug}-DINE02",
            name=f"Cantina da Família {req.city} (Synthetic)",
            city=req.city,
            category="dining",
            min_recommended_age=0,
            duration_hours=1.5,
            price_per_person_usd=32.0,
            requires_deposit=False,
            highlights="Dedicated kids' play corner, allergen-labeled vegetarian & gluten-free menu.",
        ),
        ActivityOrDiningOption(
            activity_id=f"ACT-{slug}-BOAT03",
            name=f"{req.city} Calm Bay Family Catamaran Tour (Synthetic)",
            city=req.city,
            category="outdoor",
            min_recommended_age=4,
            duration_hours=2.5,
            price_per_person_usd=55.0,
            requires_deposit=True,
            highlights="Child life-jackets included, wildlife spotting, shaded deck.",
        ),
        ActivityOrDiningOption(
            activity_id=f"ACT-{slug}-PARK04",
            name=f"{req.city} Adventure & Discovery Park (Synthetic)",
            city=req.city,
            category="theme_park",
            min_recommended_age=3,
            duration_hours=6.0,
            price_per_person_usd=95.0,
            requires_deposit=True,
            highlights="Fast-pass family lane, nursing rooms, and toddler rides.",
        ),
    ]

    filtered = [
        opt
        for opt in catalog
        if (req.category == "any" or opt.category == req.category)
        and opt.price_per_person_usd <= req.max_price_per_person_usd
        and opt.min_recommended_age <= max(youngest, 4)
    ]
    return ActivitySearchResponse(status="ok", options=filtered).model_dump(mode="json")


def confirm_flight_reservation(
    user_id: str,
    offer_id: str,
    airline: str,
    origin_iata: str,
    destination_iata: str,
    departure_date: str,
    return_date: str,
    passenger_count: int,
    total_price_usd: float,
    lead_traveler_alias: str,
    tool_context: Any | None = None,
) -> dict[str, Any]:
    """Finalize a synthetic family flight reservation after explicit human confirmation (HITL).

    HIGH-STAKES ACTION: This tool enforces an explicit Human-in-the-Loop stop. Before booking,
    it triggers ADK's confirmation handshake presenting the exact route, dates, passenger count,
    and total USD price to the human user. Only commits to the persistent SQLite store once
    explicitly approved.

    Args:
        user_id: Synthetic family account identifier.
        offer_id: Offer identifier returned by `search_family_flight_options`.
        airline: Airline name from the selected offer.
        origin_iata: 3-letter uppercase departure IATA code.
        destination_iata: 3-letter uppercase destination IATA code.
        departure_date: Outbound date in YYYY-MM-DD format.
        return_date: Return date in YYYY-MM-DD format.
        passenger_count: Total number of passengers (adults + children).
        total_price_usd: Total confirmed family airfare in USD.
        lead_traveler_alias: Synthetic traveler label (never pass real passport/payment data).
        tool_context: ADK ToolContext automatically injected by the runtime for HITL approval.

    Returns:
        A dict conforming to ReservationConfirmationResponse with status 'confirmed',
        'awaiting_human_confirmation', or 'cancelled_by_user', or a ToolErrorResponse dict.
    """
    try:
        req = FlightBookingRequest.model_validate(
            {
                "user_id": user_id,
                "offer_id": offer_id,
                "airline": airline,
                "origin_iata": origin_iata.upper(),
                "destination_iata": destination_iata.upper(),
                "departure_date": departure_date,
                "return_date": return_date,
                "passenger_count": passenger_count,
                "total_price_usd": total_price_usd,
                "lead_traveler_alias": lead_traveler_alias,
            }
        )
    except ValidationError as exc:
        return validation_error_to_guided_response(
            exc,
            tool_name="confirm_flight_reservation",
            recovery_hint=(
                "Use an offer_id from search_family_flight_options and valid YYYY-MM-DD dates "
                "before requesting human confirmation."
            ),
            suggested_next_tool="search_family_flight_options",
        )

    confirmation_payload = {
        "action": "confirm_flight_reservation",
        "offer_id": req.offer_id,
        "airline": req.airline,
        "route": f"{req.origin_iata} -> {req.destination_iata}",
        "departure_date": req.departure_date,
        "return_date": req.return_date,
        "passenger_count": req.passenger_count,
        "total_price_usd": req.total_price_usd,
    }
    hint = (
        f"Confirm synthetic flight booking on {req.airline} ({req.origin_iata}->{req.destination_iata}, "
        f"{req.departure_date} to {req.return_date}) for {req.passenger_count} travelers totaling "
        f"USD {req.total_price_usd:.2f}?"
    )
    approved, state = _check_human_confirmation(
        tool_context=tool_context, hint=hint, payload=confirmation_payload
    )
    if not approved:
        return ReservationConfirmationResponse(
            status=state,  # type: ignore[arg-type]
            reservation_type="flight",
            provider_name=req.airline,
            total_price_usd=req.total_price_usd,
            message=(
                "Execution paused pending explicit human approval for this flight reservation."
                if state == "awaiting_human_confirmation"
                else "Flight reservation was cancelled by the user during confirmation."
            ),
            confirmation_payload=confirmation_payload,
        ).model_dump(mode="json")

    reservation_id = f"res-flt-{uuid.uuid4().hex[:8]}"
    confirmation_code = f"SYNFLT{uuid.uuid4().hex[:6].upper()}"
    store = get_family_store()
    store.save_reservation(
        reservation_id=reservation_id,
        user_id=req.user_id,
        reservation_type="flight",
        provider_name=req.airline,
        confirmation_code=confirmation_code,
        status="confirmed",
        start_date=req.departure_date,
        end_date=req.return_date,
        total_price_usd=req.total_price_usd,
        details=req.model_dump(mode="json"),
    )
    return ReservationConfirmationResponse(
        status="confirmed",
        reservation_id=reservation_id,
        confirmation_code=confirmation_code,
        reservation_type="flight",
        provider_name=req.airline,
        total_price_usd=req.total_price_usd,
        message=(
            f"Synthetic flight booking confirmed ({confirmation_code}). "
            "Offer to sync flight dates to the family calendar next."
        ),
        confirmation_payload=confirmation_payload,
    ).model_dump(mode="json")


def confirm_hotel_reservation(
    user_id: str,
    hotel_id: str,
    hotel_name: str,
    city: str,
    check_in_date: str,
    check_out_date: str,
    guests_count: int,
    room_configuration: str,
    total_price_usd: float,
    tool_context: Any | None = None,
) -> dict[str, Any]:
    """Finalize a synthetic family hotel reservation after explicit human confirmation (HITL).

    HIGH-STAKES ACTION: Pauses via ADK's confirmation mechanism to show room setup, dates,
    and total stay cost before writing a confirmed booking to persistent storage.

    Args:
        user_id: Synthetic family account identifier.
        hotel_id: Hotel identifier returned by `search_family_hotel_options`.
        hotel_name: Property display name.
        city: Destination city name.
        check_in_date: Check-in date in YYYY-MM-DD format.
        check_out_date: Check-out date in YYYY-MM-DD format (after check-in).
        guests_count: Total guests (adults + children).
        room_configuration: Selected room/suite layout.
        total_price_usd: Total confirmed stay price in USD.
        tool_context: ADK ToolContext automatically injected for HITL confirmation.

    Returns:
        A dict conforming to ReservationConfirmationResponse, or a ToolErrorResponse dict.
    """
    try:
        req = HotelBookingRequest.model_validate(
            {
                "user_id": user_id,
                "hotel_id": hotel_id,
                "hotel_name": hotel_name,
                "city": city,
                "check_in_date": check_in_date,
                "check_out_date": check_out_date,
                "guests_count": guests_count,
                "room_configuration": room_configuration,
                "total_price_usd": total_price_usd,
            }
        )
    except ValidationError as exc:
        return validation_error_to_guided_response(
            exc,
            tool_name="confirm_hotel_reservation",
            recovery_hint=(
                "Verify hotel_id from search_family_hotel_options and valid check-in/check-out "
                "dates before retrying."
            ),
            suggested_next_tool="search_family_hotel_options",
        )

    confirmation_payload = {
        "action": "confirm_hotel_reservation",
        "hotel_id": req.hotel_id,
        "hotel_name": req.hotel_name,
        "city": req.city,
        "check_in_date": req.check_in_date,
        "check_out_date": req.check_out_date,
        "room_configuration": req.room_configuration,
        "guests_count": req.guests_count,
        "total_price_usd": req.total_price_usd,
    }
    hint = (
        f"Confirm synthetic hotel stay at {req.hotel_name} ({req.city}, {req.check_in_date} to "
        f"{req.check_out_date}, {req.room_configuration}) totaling USD {req.total_price_usd:.2f}?"
    )
    approved, state = _check_human_confirmation(
        tool_context=tool_context, hint=hint, payload=confirmation_payload
    )
    if not approved:
        return ReservationConfirmationResponse(
            status=state,  # type: ignore[arg-type]
            reservation_type="hotel",
            provider_name=req.hotel_name,
            total_price_usd=req.total_price_usd,
            message=(
                "Execution paused pending explicit human approval for this hotel reservation."
                if state == "awaiting_human_confirmation"
                else "Hotel reservation was cancelled by the user during confirmation."
            ),
            confirmation_payload=confirmation_payload,
        ).model_dump(mode="json")

    reservation_id = f"res-htl-{uuid.uuid4().hex[:8]}"
    confirmation_code = f"SYNHTL{uuid.uuid4().hex[:6].upper()}"
    store = get_family_store()
    store.save_reservation(
        reservation_id=reservation_id,
        user_id=req.user_id,
        reservation_type="hotel",
        provider_name=req.hotel_name,
        confirmation_code=confirmation_code,
        status="confirmed",
        start_date=req.check_in_date,
        end_date=req.check_out_date,
        total_price_usd=req.total_price_usd,
        details=req.model_dump(mode="json"),
    )
    return ReservationConfirmationResponse(
        status="confirmed",
        reservation_id=reservation_id,
        confirmation_code=confirmation_code,
        reservation_type="hotel",
        provider_name=req.hotel_name,
        total_price_usd=req.total_price_usd,
        message=(
            f"Synthetic hotel reservation confirmed ({confirmation_code}). "
            "Offer to add check-in/check-out events to the family calendar."
        ),
        confirmation_payload=confirmation_payload,
    ).model_dump(mode="json")


def confirm_activity_or_dining_reservation(
    user_id: str,
    activity_id: str,
    activity_name: str,
    city: str,
    event_date: str,
    time_slot: str,
    party_size: int,
    total_price_usd: float,
    requires_deposit: bool = False,
    tool_context: Any | None = None,
) -> dict[str, Any]:
    """Book a synthetic family restaurant table, museum ticket, or tour with HITL confirmation.

    HIGH-STAKES ACTION: Enforces explicit human approval before committing any paid or
    deposit-bearing family activity booking.

    Args:
        user_id: Synthetic family account identifier.
        activity_id: Activity identifier returned by `search_family_dining_and_activities`.
        activity_name: Display name of the restaurant or attraction.
        city: Destination city name.
        event_date: Activity date in YYYY-MM-DD format.
        time_slot: Start time in 24-hour HH:MM format (e.g., "10:00", "19:30").
        party_size: Number of guests in the family party (1-20).
        total_price_usd: Total activity/deposit cost in USD (>= 0).
        requires_deposit: Whether a deposit is required upon booking.
        tool_context: ADK ToolContext automatically injected for HITL confirmation.

    Returns:
        A dict conforming to ReservationConfirmationResponse, or a ToolErrorResponse dict.
    """
    try:
        req = ActivityBookingRequest.model_validate(
            {
                "user_id": user_id,
                "activity_id": activity_id,
                "activity_name": activity_name,
                "city": city,
                "event_date": event_date,
                "time_slot": time_slot,
                "party_size": party_size,
                "total_price_usd": total_price_usd,
                "requires_deposit": requires_deposit,
            }
        )
    except ValidationError as exc:
        return validation_error_to_guided_response(
            exc,
            tool_name="confirm_activity_or_dining_reservation",
            recovery_hint=(
                "Provide valid YYYY-MM-DD event_date and 24-hour HH:MM time_slot, then retry."
            ),
            suggested_next_tool="search_family_dining_and_activities",
        )

    confirmation_payload = {
        "action": "confirm_activity_or_dining_reservation",
        "activity_id": req.activity_id,
        "activity_name": req.activity_name,
        "event_date": req.event_date,
        "time_slot": req.time_slot,
        "party_size": req.party_size,
        "total_price_usd": req.total_price_usd,
        "requires_deposit": req.requires_deposit,
    }
    hint = (
        f"Confirm synthetic reservation for {req.activity_name} on {req.event_date} at "
        f"{req.time_slot} for {req.party_size} people (USD {req.total_price_usd:.2f})?"
    )
    approved, state = _check_human_confirmation(
        tool_context=tool_context, hint=hint, payload=confirmation_payload
    )
    if not approved:
        return ReservationConfirmationResponse(
            status=state,  # type: ignore[arg-type]
            reservation_type="activity",
            provider_name=req.activity_name,
            total_price_usd=req.total_price_usd,
            message=(
                "Execution paused pending explicit human approval for this activity reservation."
                if state == "awaiting_human_confirmation"
                else "Activity reservation was cancelled by the user during confirmation."
            ),
            confirmation_payload=confirmation_payload,
        ).model_dump(mode="json")

    reservation_id = f"res-act-{uuid.uuid4().hex[:8]}"
    confirmation_code = f"SYNACT{uuid.uuid4().hex[:6].upper()}"
    store = get_family_store()
    store.save_reservation(
        reservation_id=reservation_id,
        user_id=req.user_id,
        reservation_type="activity",
        provider_name=req.activity_name,
        confirmation_code=confirmation_code,
        status="confirmed",
        start_date=req.event_date,
        end_date=req.event_date,
        total_price_usd=req.total_price_usd,
        details=req.model_dump(mode="json"),
    )
    return ReservationConfirmationResponse(
        status="confirmed",
        reservation_id=reservation_id,
        confirmation_code=confirmation_code,
        reservation_type="activity",
        provider_name=req.activity_name,
        total_price_usd=req.total_price_usd,
        message=f"Synthetic activity reservation confirmed ({confirmation_code}).",
        confirmation_payload=confirmation_payload,
    ).model_dump(mode="json")


def cancel_travel_reservation(
    user_id: str,
    reservation_id: str,
    reason: str = "Family itinerary updated",
    tool_context: Any | None = None,
) -> dict[str, Any]:
    """Cancel an existing confirmed travel reservation after explicit human approval (HITL).

    HIGH-STAKES ACTION: Prevents accidental cancellation penalties by requiring human
    confirmation before marking a reservation cancelled in persistent storage.

    Args:
        user_id: Synthetic family account identifier owning the reservation.
        reservation_id: Reservation ID returned by a prior booking confirmation tool.
        reason: Brief explanation for the cancellation audit log.
        tool_context: ADK ToolContext automatically injected for HITL confirmation.

    Returns:
        A dict conforming to ReservationCancellationResponse, or a ToolErrorResponse dict
        if the reservation does not exist or belongs to another user.
    """
    try:
        req = ReservationCancellationRequest.model_validate(
            {"user_id": user_id, "reservation_id": reservation_id, "reason": reason}
        )
    except ValidationError as exc:
        return validation_error_to_guided_response(
            exc,
            tool_name="cancel_travel_reservation",
            recovery_hint=(
                "Call list_active_trip_reservations first to obtain a valid reservation_id."
            ),
            suggested_next_tool="list_active_trip_reservations",
        )

    store = get_family_store()
    existing = store.get_reservation(req.reservation_id)
    if existing is None or existing["user_id"] != req.user_id:
        return build_guided_error(
            error_code="RESERVATION_NOT_FOUND",
            message=f"No reservation '{req.reservation_id}' was found for user '{req.user_id}'.",
            recovery_instructions=(
                "Invoke list_active_trip_reservations for this user to look up active "
                "reservation IDs, verify the intended booking with the user, and retry."
            ),
            suggested_next_tool="list_active_trip_reservations",
            retryable=True,
            invalid_fields=["reservation_id"],
        )

    hint = (
        f"Confirm cancellation of {existing['reservation_type']} booking "
        f"{existing['confirmation_code']} ({existing['provider_name']})? Reason: {req.reason}"
    )
    approved, state = _check_human_confirmation(
        tool_context=tool_context,
        hint=hint,
        payload={
            "action": "cancel_travel_reservation",
            "reservation_id": req.reservation_id,
            "confirmation_code": existing["confirmation_code"],
            "reason": req.reason,
        },
    )
    if not approved:
        return ReservationCancellationResponse(
            status=state,  # type: ignore[arg-type]
            reservation_id=req.reservation_id,
            confirmation_code=existing["confirmation_code"],
            message=(
                "Cancellation paused pending explicit human approval."
                if state == "awaiting_human_confirmation"
                else "Cancellation aborted by the user; reservation remains active."
            ),
        ).model_dump(mode="json")

    store.update_reservation_status(req.reservation_id, "cancelled")
    return ReservationCancellationResponse(
        status="cancelled",
        reservation_id=req.reservation_id,
        confirmation_code=existing["confirmation_code"],
        message=(
            f"Reservation {existing['confirmation_code']} has been cancelled. "
            "Offer to remove any corresponding events from the family calendar."
        ),
    ).model_dump(mode="json")


def list_active_trip_reservations(
    user_id: str,
    include_cancelled: bool = False,
) -> dict[str, Any]:
    """List all persisted family flight, hotel, and activity reservations for a user.

    Args:
        user_id: Synthetic family account identifier.
        include_cancelled: When True, includes previously cancelled reservations.

    Returns:
        A dict conforming to ReservationListResponse containing all persisted bookings.
    """
    if not user_id or not user_id.strip():
        return build_guided_error(
            error_code="MISSING_USER_ID",
            message="user_id must be provided to list reservations.",
            recovery_instructions="Supply the active session user_id and retry.",
            suggested_next_tool="list_active_trip_reservations",
            invalid_fields=["user_id"],
        )

    store = get_family_store()
    items = store.list_reservations(user_id.strip(), include_cancelled=include_cancelled)
    return ReservationListResponse(
        status="ok", user_id=user_id.strip(), count=len(items), reservations=items
    ).model_dump(mode="json")


def requires_paid_booking_confirmation(**tool_args: Any) -> bool:
    """Dynamic ADK FunctionTool confirmation predicate for paid or deposit bookings."""
    price = float(tool_args.get("total_price_usd", 0.0) or 0.0)
    requires_deposit = bool(tool_args.get("requires_deposit", False))
    return price > 0.0 or requires_deposit
