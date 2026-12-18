"""Public exports and ADK HITL FunctionTool wrappers for Family Travel Concierge tools."""

from __future__ import annotations

from typing import Any

from travel_concierge.tools.calendar_tools import (
    check_family_calendar_availability,
    delete_trip_calendar_event,
    list_scheduled_trip_calendar_events,
    schedule_trip_itinerary_to_calendar,
)
from travel_concierge.tools.errors import build_guided_error, validation_error_to_guided_response
from travel_concierge.tools.itinerary_tools import (
    build_day_by_day_family_itinerary,
    estimate_family_trip_budget,
    recall_family_travel_preferences,
    save_family_travel_preferences,
    search_family_friendly_destinations,
)
from travel_concierge.tools.reservation_tools import (
    cancel_travel_reservation,
    confirm_activity_or_dining_reservation,
    confirm_flight_reservation,
    confirm_hotel_reservation,
    list_active_trip_reservations,
    requires_paid_booking_confirmation,
    search_family_dining_and_activities,
    search_family_flight_options,
    search_family_hotel_options,
)


def build_reservation_toolset() -> list[Any]:
    """Wrap high-stakes reservation tools with ADK's native FunctionTool HITL confirmation gate."""
    from google.adk.tools import FunctionTool

    return [
        search_family_flight_options,
        search_family_hotel_options,
        search_family_dining_and_activities,
        list_active_trip_reservations,
        FunctionTool(confirm_flight_reservation, require_confirmation=True),
        FunctionTool(
            confirm_hotel_reservation,
            require_confirmation=requires_paid_booking_confirmation,
        ),
        FunctionTool(
            confirm_activity_or_dining_reservation,
            require_confirmation=requires_paid_booking_confirmation,
        ),
        FunctionTool(cancel_travel_reservation, require_confirmation=True),
    ]


def build_calendar_toolset() -> list[Any]:
    """Wrap calendar write/delete tools with ADK's native FunctionTool HITL confirmation gate."""
    from google.adk.tools import FunctionTool

    return [
        check_family_calendar_availability,
        list_scheduled_trip_calendar_events,
        FunctionTool(schedule_trip_itinerary_to_calendar, require_confirmation=True),
        FunctionTool(delete_trip_calendar_event, require_confirmation=True),
    ]


__all__ = [
    "build_calendar_toolset",
    "build_day_by_day_family_itinerary",
    "build_guided_error",
    "build_reservation_toolset",
    "cancel_travel_reservation",
    "check_family_calendar_availability",
    "confirm_activity_or_dining_reservation",
    "confirm_flight_reservation",
    "confirm_hotel_reservation",
    "delete_trip_calendar_event",
    "estimate_family_trip_budget",
    "list_active_trip_reservations",
    "list_scheduled_trip_calendar_events",
    "recall_family_travel_preferences",
    "requires_paid_booking_confirmation",
    "save_family_travel_preferences",
    "schedule_trip_itinerary_to_calendar",
    "search_family_dining_and_activities",
    "search_family_flight_options",
    "search_family_friendly_destinations",
    "search_family_hotel_options",
    "validation_error_to_guided_response",
]
