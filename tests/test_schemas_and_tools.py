"""Tests verifying Category 1 (Tool & Interface Design): docstrings, naming, schemas, guided errors."""

from __future__ import annotations

import inspect

import pytest
from pydantic import ValidationError

from eval.run_evaluation import TOOL_REGISTRY
from travel_concierge.schemas.models import (
    FlightSearchRequest,
    get_all_tool_json_schemas,
)
from travel_concierge.tools.calendar_tools import (
    check_family_calendar_availability,
    schedule_trip_itinerary_to_calendar,
)
from travel_concierge.tools.itinerary_tools import (
    build_day_by_day_family_itinerary,
    estimate_family_trip_budget,
    recall_family_travel_preferences,
    save_family_travel_preferences,
    search_family_friendly_destinations,
)
from travel_concierge.tools.reservation_tools import (
    cancel_travel_reservation,
    search_family_dining_and_activities,
    search_family_flight_options,
    search_family_hotel_options,
)


def test_every_tool_has_comprehensive_docstring_and_descriptive_name():
    vague_names = {"update", "do_task", "run", "process", "handle", "book", "search"}
    for name, fn in TOOL_REGISTRY.items():
        assert name not in vague_names, f"Tool name '{name}' is too generic"
        assert "_" in name and len(name.split("_")) >= 3, (
            f"Tool name '{name}' should clearly describe action and domain object"
        )
        doc = inspect.getdoc(fn) or ""
        assert len(doc) >= 120, f"Tool '{name}' docstring is too short"
        assert "Args:" in doc and "Returns:" in doc, (
            f"Tool '{name}' docstring must document Args and Returns"
        )


def test_explicit_json_schemas_forbid_extra_fields():
    schemas = get_all_tool_json_schemas()
    assert len(schemas) >= 20
    assert "FlightSearchRequest" in schemas
    assert "CalendarScheduleRequest" in schemas
    assert "ToolErrorResponse" in schemas

    with pytest.raises(ValidationError):
        FlightSearchRequest.model_validate(
            {
                "origin_iata": "GRU",
                "destination_iata": "FLN",
                "departure_date": "2026-07-10",
                "return_date": "2026-07-15",
                "adults": 2,
                "hallucinated_extra_arg": "should_fail",
            }
        )


def test_guided_error_handling_for_invalid_dates_and_missing_records(isolated_family_store):
    flight_err = search_family_flight_options(
        origin_iata="GRU",
        destination_iata="LIS",
        departure_date="2026-08-20",
        return_date="2026-08-10",
        adults=2,
    )
    assert flight_err["status"] == "error"
    assert flight_err["error_code"] == "INVALID_TOOL_ARGUMENTS"
    assert "recovery_instructions" in flight_err and len(flight_err["recovery_instructions"]) > 20
    assert flight_err["suggested_next_tool"] == "search_family_flight_options"

    hotel_err = search_family_hotel_options(
        city="Lisbon",
        check_in_date="2026-07-10",
        check_out_date="2026-07-15",
        adults=2,
        children=2,
        max_nightly_rate_usd=50.0,
    )
    assert hotel_err["status"] == "error"
    assert hotel_err["error_code"] == "NO_FAMILY_HOTELS_IN_BUDGET"
    assert "195" in hotel_err["recovery_instructions"]

    cancel_err = cancel_travel_reservation(user_id="family_a", reservation_id="res-nonexistent")
    assert cancel_err["status"] == "error"
    assert cancel_err["error_code"] == "RESERVATION_NOT_FOUND"
    assert cancel_err["suggested_next_tool"] == "list_active_trip_reservations"


def test_end_to_end_itinerary_budget_and_preferences_flow(isolated_family_store):
    saved = save_family_travel_preferences(
        user_id="family_silva",
        adults=2,
        children_ages=[4, 8],
        home_airport_iata="gru",
        max_total_budget_usd=4500.0,
        dietary_restrictions=["vegetarian"],
        preferred_language="pt-BR",
        notes="Prefers calm beaches and direct daytime flights",
    )
    assert saved["status"] == "ok"
    assert saved["profile"]["home_airport_iata"] == "GRU"

    recalled = recall_family_travel_preferences(
        user_id="family_silva", query="calm beaches vegetarian kids"
    )
    assert recalled["status"] == "ok"
    assert recalled["profile"]["adults"] == 2
    assert len(recalled["recalled_memories"]) >= 1

    destinations = search_family_friendly_destinations(
        travel_month=1,
        trip_duration_days=6,
        max_budget_usd=3500.0,
        children_ages=[4, 8],
        interests=["beach", "nature"],
        region_preference="brazil",
    )
    assert destinations["status"] == "ok"
    assert any(d["city"] == "Florianópolis" for d in destinations["destinations"])

    itinerary = build_day_by_day_family_itinerary(
        destination_city="Florianópolis",
        start_date="2026-07-10",
        end_date="2026-07-13",
        adults=2,
        children_ages=[4, 8],
        max_budget_usd=4500.0,
    )
    assert itinerary["status"] == "ok"
    assert itinerary["total_days"] == 4
    assert itinerary["has_young_children"] is True
    assert "nap" in itinerary["daily_plan"][0]["rest_or_nap_window"].lower()

    budget = estimate_family_trip_budget(
        destination_city="Florianópolis",
        nights=3,
        adults=2,
        children_count=2,
        max_budget_usd=4500.0,
    )
    assert budget["status"] == "ok"
    assert budget["within_budget"] is True
    assert budget["total_estimated_brl"] > budget["total_estimated_usd"]


def test_flight_and_activity_search_filters_red_eye_and_age():
    flights = search_family_flight_options(
        origin_iata="GRU",
        destination_iata="FLN",
        departure_date="2026-07-10",
        return_date="2026-07-15",
        adults=2,
        children=2,
        direct_only=True,
        avoid_red_eye=True,
    )
    assert flights["status"] == "ok"
    assert len(flights["options"]) == 1
    assert all(opt["stops"] == 0 and opt["kid_friendly_timing"] for opt in flights["options"])

    activities = search_family_dining_and_activities(
        city="Florianópolis", category="dining", children_ages=[3, 7]
    )
    assert activities["status"] == "ok"
    assert len(activities["options"]) == 1


def test_calendar_conflict_detection_returns_guided_recovery(isolated_family_store):
    isolated_family_store.save_calendar_event(
        event_id="evt-existing-1",
        user_id="family_silva",
        calendar_id="primary",
        title="Kids Dentist Appointment",
        start_iso="2026-07-10T09:00:00Z",
        end_iso="2026-07-10T11:00:00Z",
        location="Clinic",
        description="Routine checkup",
        attendees=[],
    )

    avail = check_family_calendar_availability(
        user_id="family_silva",
        start_iso="2026-07-10T08:00:00Z",
        end_iso="2026-07-10T14:00:00Z",
    )
    assert avail["is_available"] is False
    assert avail["conflicts"][0]["title"] == "Kids Dentist Appointment"

    conflict_err = schedule_trip_itinerary_to_calendar(
        user_id="family_silva",
        events=[
            {
                "title": "Flight GRU -> FLN",
                "start_iso": "2026-07-10T09:30:00Z",
                "end_iso": "2026-07-10T12:00:00Z",
            }
        ],
        allow_overlap=False,
    )
    assert conflict_err["status"] == "error"
    assert conflict_err["error_code"] == "CALENDAR_CONFLICT_DETECTED"
    assert conflict_err["suggested_next_tool"] == "check_family_calendar_availability"
