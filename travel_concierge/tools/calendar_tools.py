"""Hybrid Google Calendar integration tools (Synthetic SQLite default + Real Google Calendar v3 API).

Supports two execution backends configured via `CALENDAR_BACKEND`:
- `synthetic` (default): Safe, deterministic SQLite calendar store for offline dev, tests, and
  automated grading without requiring external OAuth credentials.
- `google_calendar`: Connects to the official Google Calendar v3 API using OAuth credentials
  injected securely through Google Cloud Secret Manager (`SecretProvider`)—zero hardcoded tokens.

Write/delete calendar tools enforce Human-in-the-Loop (HITL) confirmation before modifying events.
"""

from __future__ import annotations

import uuid
from typing import Any

from pydantic import ValidationError

from travel_concierge.config.settings import AppSettings, get_settings
from travel_concierge.memory.vector_memory_store import get_family_store
from travel_concierge.observability.logging import get_logger
from travel_concierge.schemas.models import (
    CalendarAvailabilityRequest,
    CalendarAvailabilityResponse,
    CalendarConflictItem,
    CalendarDeleteRequest,
    CalendarDeleteResponse,
    CalendarEventRecord,
    CalendarScheduleRequest,
    CalendarScheduleResponse,
)
from travel_concierge.security.secret_manager import (
    SecretNotFoundError,
    SecretProvider,
    get_secret_provider,
)
from travel_concierge.tools.errors import build_guided_error, validation_error_to_guided_response
from travel_concierge.tools.reservation_tools import _check_human_confirmation

logger = get_logger(__name__)


def _build_google_calendar_service(
    settings: AppSettings, secret_provider: SecretProvider
) -> Any:
    """Construct an authenticated Google Calendar v3 client using Secret Manager credentials."""
    oauth_info = secret_provider.get_json_secret(
        settings.google_calendar_secret_id,
        env_var_fallback="GOOGLE_CALENDAR_OAUTH_JSON",
        required=True,
    )
    try:
        from google.oauth2.credentials import Credentials  # type: ignore[import-untyped]
        from googleapiclient.discovery import build  # type: ignore[import-untyped]
    except ImportError as exc:
        raise RuntimeError(
            "Google Calendar API libraries are not installed. Install with: pip install '.[gcp]'"
        ) from exc

    creds = Credentials.from_authorized_user_info(
        oauth_info, scopes=["https://www.googleapis.com/auth/calendar"]
    )
    return build("calendar", "v3", credentials=creds, cache_discovery=False)


def check_family_calendar_availability(
    user_id: str,
    start_iso: str,
    end_iso: str,
    calendar_id: str = "primary",
) -> dict[str, Any]:
    """Check the family calendar for conflicting commitments during a proposed vacation window.

    Uses the synthetic SQLite calendar when `CALENDAR_BACKEND=synthetic`, or queries the real
    Google Calendar v3 API via Secret Manager OAuth credentials when `CALENDAR_BACKEND=google_calendar`.

    Args:
        user_id: Synthetic family account identifier.
        start_iso: Start timestamp in ISO-8601 format (e.g., "2026-07-10T08:00:00Z").
        end_iso: End timestamp in ISO-8601 format strictly after start_iso.
        calendar_id: Target calendar ID (defaults to "primary").

    Returns:
        A dict conforming to CalendarAvailabilityResponse indicating whether the window is
        conflict-free along with any overlapping events, or a ToolErrorResponse dict.
    """
    try:
        req = CalendarAvailabilityRequest.model_validate(
            {
                "user_id": user_id,
                "start_iso": start_iso,
                "end_iso": end_iso,
                "calendar_id": calendar_id,
            }
        )
    except ValidationError as exc:
        return validation_error_to_guided_response(
            exc,
            tool_name="check_family_calendar_availability",
            recovery_hint=(
                "Provide valid ISO-8601 timestamps (e.g. 2026-07-10T09:00:00Z) with "
                "end_iso strictly after start_iso, then retry."
            ),
        )

    settings = get_settings()
    if settings.calendar_backend == "google_calendar":
        try:
            service = _build_google_calendar_service(settings, get_secret_provider())
            response = (
                service.events()
                .list(
                    calendarId=req.calendar_id,
                    timeMin=req.start_iso,
                    timeMax=req.end_iso,
                    singleEvents=True,
                    orderBy="startTime",
                )
                .execute()
            )
            conflicts = [
                CalendarConflictItem(
                    event_id=str(item.get("id", "")),
                    title=str(item.get("summary", "Busy")),
                    start_iso=str(
                        item.get("start", {}).get("dateTime")
                        or item.get("start", {}).get("date", "")
                    ),
                    end_iso=str(
                        item.get("end", {}).get("dateTime")
                        or item.get("end", {}).get("date", "")
                    ),
                )
                for item in response.get("items", [])
            ]
            return CalendarAvailabilityResponse(
                status="ok",
                backend="google_calendar",
                calendar_id=req.calendar_id,
                is_available=len(conflicts) == 0,
                conflicts=conflicts,
            ).model_dump(mode="json")
        except (SecretNotFoundError, RuntimeError, Exception) as exc:
            return build_guided_error(
                error_code="GOOGLE_CALENDAR_UNAVAILABLE",
                message=f"Could not query live Google Calendar API: {exc}",
                recovery_instructions=(
                    "Inform the user that live Google Calendar credentials are not configured in "
                    "Secret Manager (`google-calendar-oauth-credentials`). Suggest either adding "
                    "the OAuth secret or switching CALENDAR_BACKEND=synthetic for offline preview."
                ),
                retryable=False,
            )

    store = get_family_store()
    existing = store.list_calendar_events(
        req.user_id, start_iso=req.start_iso, end_iso=req.end_iso
    )
    conflicts = [
        CalendarConflictItem(
            event_id=evt["event_id"],
            title=evt["title"],
            start_iso=evt["start_iso"],
            end_iso=evt["end_iso"],
        )
        for evt in existing
    ]
    return CalendarAvailabilityResponse(
        status="ok",
        backend="synthetic",
        calendar_id=req.calendar_id,
        is_available=len(conflicts) == 0,
        conflicts=conflicts,
    ).model_dump(mode="json")


def schedule_trip_itinerary_to_calendar(
    user_id: str,
    events: list[dict[str, Any]],
    calendar_id: str = "primary",
    allow_overlap: bool = False,
    tool_context: Any | None = None,
) -> dict[str, Any]:
    """Sync confirmed family trip events (flights, hotel check-in, tours) to Google Calendar (HITL).

    HIGH-STAKES ACTION: Performs conflict detection first (returning a guided recovery error if
    overlaps are detected and `allow_overlap=False`) and enforces explicit Human-in-the-Loop
    confirmation before creating any events in the calendar.

    Args:
        user_id: Synthetic family account identifier.
        events: Non-empty list of event objects, each containing:
            - title (str): Clear event title (e.g., "Flight GRU -> FLN (SA402)")
            - start_iso (str): ISO-8601 start timestamp
            - end_iso (str): ISO-8601 end timestamp strictly after start_iso
            - location (str, optional): Venue or airport location
            - description (str, optional): Confirmation code & family notes (PII-scrubbed)
            - attendees (list[str], optional): Synthetic attendee emails/labels
        calendar_id: Target calendar ID (defaults to "primary").
        allow_overlap: If False, aborts with a guided conflict error when an existing event overlaps.
        tool_context: ADK ToolContext automatically injected for HITL approval.

    Returns:
        A dict conforming to CalendarScheduleResponse with status 'scheduled',
        'awaiting_human_confirmation', or 'cancelled_by_user', or a ToolErrorResponse dict.
    """
    try:
        req = CalendarScheduleRequest.model_validate(
            {
                "user_id": user_id,
                "calendar_id": calendar_id,
                "events": events,
                "allow_overlap": allow_overlap,
            }
        )
    except ValidationError as exc:
        return validation_error_to_guided_response(
            exc,
            tool_name="schedule_trip_itinerary_to_calendar",
            recovery_hint=(
                "Each event must have title, start_iso, and end_iso (ISO-8601 with end > start). "
                "Fix invalid entries and retry schedule_trip_itinerary_to_calendar."
            ),
        )

    settings = get_settings()
    store = get_family_store()

    # Pre-flight conflict detection before asking the human to confirm writes.
    if not req.allow_overlap and settings.calendar_backend == "synthetic":
        detected_conflicts: list[dict[str, str]] = []
        for item in req.events:
            overlaps = store.list_calendar_events(
                req.user_id, start_iso=item.start_iso, end_iso=item.end_iso
            )
            for ov in overlaps:
                detected_conflicts.append(
                    {
                        "proposed_event": item.title,
                        "conflicting_event": ov["title"],
                        "conflict_window": f"{ov['start_iso']} - {ov['end_iso']}",
                    }
                )
        if detected_conflicts:
            return build_guided_error(
                error_code="CALENDAR_CONFLICT_DETECTED",
                message=(
                    f"Detected {len(detected_conflicts)} calendar overlap(s) with existing family "
                    f"commitments: {detected_conflicts}"
                ),
                recovery_instructions=(
                    "Present the conflicting events to the user and ask whether to reschedule the "
                    "trip item to an open slot (check check_family_calendar_availability) or re-call "
                    "schedule_trip_itinerary_to_calendar with allow_overlap=True."
                ),
                suggested_next_tool="check_family_calendar_availability",
                retryable=True,
            )

    event_titles = [e.title for e in req.events]
    hint = (
        f"Confirm adding {len(req.events)} trip event(s) to {settings.calendar_backend} calendar "
        f"'{req.calendar_id}': {', '.join(event_titles[:5])}?"
    )
    approved, state = _check_human_confirmation(
        tool_context=tool_context,
        hint=hint,
        payload={
            "action": "schedule_trip_itinerary_to_calendar",
            "calendar_id": req.calendar_id,
            "backend": settings.calendar_backend,
            "event_count": len(req.events),
            "titles": event_titles,
        },
    )
    if not approved:
        return CalendarScheduleResponse(
            status=state,  # type: ignore[arg-type]
            backend=settings.calendar_backend,
            scheduled_count=0,
            events=[],
            message=(
                "Calendar sync paused pending explicit human approval."
                if state == "awaiting_human_confirmation"
                else "Calendar sync cancelled by the user; no calendar changes were made."
            ),
        ).model_dump(mode="json")

    created_records: list[CalendarEventRecord] = []
    if settings.calendar_backend == "google_calendar":
        try:
            service = _build_google_calendar_service(settings, get_secret_provider())
            for item in req.events:
                body: dict[str, Any] = {
                    "summary": item.title,
                    "location": item.location,
                    "description": item.description,
                    "start": {"dateTime": item.start_iso},
                    "end": {"dateTime": item.end_iso},
                }
                if item.attendees:
                    body["attendees"] = [{"email": addr} for addr in item.attendees]
                created = (
                    service.events()
                    .insert(calendarId=req.calendar_id, body=body)
                    .execute()
                )
                created_records.append(
                    CalendarEventRecord(
                        event_id=str(created["id"]),
                        calendar_id=req.calendar_id,
                        title=item.title,
                        start_iso=item.start_iso,
                        end_iso=item.end_iso,
                        location=item.location,
                        status="confirmed",
                        html_link=created.get("htmlLink"),
                    )
                )
        except (SecretNotFoundError, RuntimeError, Exception) as exc:
            return build_guided_error(
                error_code="GOOGLE_CALENDAR_WRITE_FAILED",
                message=f"Failed to insert events into live Google Calendar: {exc}",
                recovery_instructions=(
                    "Verify Secret Manager secret 'google-calendar-oauth-credentials' has "
                    "https://www.googleapis.com/auth/calendar scope, or switch to synthetic mode."
                ),
                retryable=False,
            )
    else:
        for item in req.events:
            event_id = f"cal-evt-{uuid.uuid4().hex[:8]}"
            saved = store.save_calendar_event(
                event_id=event_id,
                user_id=req.user_id,
                calendar_id=req.calendar_id,
                title=item.title,
                start_iso=item.start_iso,
                end_iso=item.end_iso,
                location=item.location,
                description=item.description,
                attendees=item.attendees,
            )
            created_records.append(
                CalendarEventRecord(
                    event_id=saved["event_id"],
                    calendar_id=saved["calendar_id"],
                    title=saved["title"],
                    start_iso=saved["start_iso"],
                    end_iso=saved["end_iso"],
                    location=saved["location"],
                    status=saved["status"],
                    html_link=None,
                )
            )

    return CalendarScheduleResponse(
        status="scheduled",
        backend=settings.calendar_backend,
        scheduled_count=len(created_records),
        events=created_records,
        message=(
            f"Successfully scheduled {len(created_records)} family trip event(s) on "
            f"{settings.calendar_backend} calendar '{req.calendar_id}'."
        ),
    ).model_dump(mode="json")


def delete_trip_calendar_event(
    user_id: str,
    event_id: str,
    calendar_id: str = "primary",
    tool_context: Any | None = None,
) -> dict[str, Any]:
    """Remove an existing trip event from the family calendar after explicit human confirmation.

    HIGH-STAKES ACTION: Requires HITL approval before deleting any calendar entry.

    Args:
        user_id: Synthetic family account identifier.
        event_id: Calendar event ID returned by `schedule_trip_itinerary_to_calendar` or list tool.
        calendar_id: Target calendar ID (defaults to "primary").
        tool_context: ADK ToolContext automatically injected for HITL approval.

    Returns:
        A dict conforming to CalendarDeleteResponse, or a ToolErrorResponse dict.
    """
    try:
        req = CalendarDeleteRequest.model_validate(
            {"user_id": user_id, "event_id": event_id, "calendar_id": calendar_id}
        )
    except ValidationError as exc:
        return validation_error_to_guided_response(
            exc,
            tool_name="delete_trip_calendar_event",
            recovery_hint="Call list_scheduled_trip_calendar_events to find a valid event_id.",
            suggested_next_tool="list_scheduled_trip_calendar_events",
        )

    settings = get_settings()
    hint = f"Confirm permanently removing calendar event '{req.event_id}' from '{req.calendar_id}'?"
    approved, state = _check_human_confirmation(
        tool_context=tool_context,
        hint=hint,
        payload={
            "action": "delete_trip_calendar_event",
            "event_id": req.event_id,
            "calendar_id": req.calendar_id,
        },
    )
    if not approved:
        return CalendarDeleteResponse(
            status=state,  # type: ignore[arg-type]
            backend=settings.calendar_backend,
            event_id=req.event_id,
            message=(
                "Calendar deletion paused pending explicit human approval."
                if state == "awaiting_human_confirmation"
                else "Calendar event deletion cancelled by the user."
            ),
        ).model_dump(mode="json")

    if settings.calendar_backend == "google_calendar":
        try:
            service = _build_google_calendar_service(settings, get_secret_provider())
            service.events().delete(calendarId=req.calendar_id, eventId=req.event_id).execute()
        except Exception as exc:
            return build_guided_error(
                error_code="GOOGLE_CALENDAR_DELETE_FAILED",
                message=f"Could not delete event '{req.event_id}' from Google Calendar: {exc}",
                recovery_instructions=(
                    "Verify the event_id via list_scheduled_trip_calendar_events and ensure OAuth "
                    "credentials are valid."
                ),
                suggested_next_tool="list_scheduled_trip_calendar_events",
            )
    else:
        deleted = get_family_store().delete_calendar_event(req.user_id, req.event_id)
        if not deleted:
            return build_guided_error(
                error_code="CALENDAR_EVENT_NOT_FOUND",
                message=f"No active calendar event '{req.event_id}' found for user '{req.user_id}'.",
                recovery_instructions=(
                    "Call list_scheduled_trip_calendar_events to confirm the exact event_id "
                    "before retrying delete_trip_calendar_event."
                ),
                suggested_next_tool="list_scheduled_trip_calendar_events",
                invalid_fields=["event_id"],
            )

    return CalendarDeleteResponse(
        status="deleted",
        backend=settings.calendar_backend,
        event_id=req.event_id,
        message=f"Calendar event '{req.event_id}' was removed successfully.",
    ).model_dump(mode="json")


def list_scheduled_trip_calendar_events(
    user_id: str,
    start_iso: str | None = None,
    end_iso: str | None = None,
    calendar_id: str = "primary",
) -> dict[str, Any]:
    """List scheduled family trip events from the active calendar backend.

    Args:
        user_id: Synthetic family account identifier.
        start_iso: Optional ISO-8601 lower bound filter.
        end_iso: Optional ISO-8601 upper bound filter.
        calendar_id: Target calendar ID (defaults to "primary").

    Returns:
        A dict listing scheduled calendar events along with the active backend mode.
    """
    if not user_id or not user_id.strip():
        return build_guided_error(
            error_code="MISSING_USER_ID",
            message="user_id must be a non-empty string.",
            recovery_instructions="Provide the session user_id and retry.",
            suggested_next_tool="list_scheduled_trip_calendar_events",
            invalid_fields=["user_id"],
        )

    settings = get_settings()
    if settings.calendar_backend == "google_calendar":
        try:
            service = _build_google_calendar_service(settings, get_secret_provider())
            kwargs: dict[str, Any] = {
                "calendarId": calendar_id,
                "singleEvents": True,
                "orderBy": "startTime",
            }
            if start_iso:
                kwargs["timeMin"] = start_iso
            if end_iso:
                kwargs["timeMax"] = end_iso
            resp = service.events().list(**kwargs).execute()
            events = [
                {
                    "event_id": item.get("id", ""),
                    "title": item.get("summary", ""),
                    "start_iso": item.get("start", {}).get("dateTime", ""),
                    "end_iso": item.get("end", {}).get("dateTime", ""),
                    "location": item.get("location", ""),
                    "status": item.get("status", "confirmed"),
                }
                for item in resp.get("items", [])
            ]
            return {
                "status": "ok",
                "backend": "google_calendar",
                "count": len(events),
                "events": events,
            }
        except Exception as exc:
            return build_guided_error(
                error_code="GOOGLE_CALENDAR_LIST_FAILED",
                message=f"Could not list events from live Google Calendar: {exc}",
                recovery_instructions=(
                    "Check Secret Manager OAuth credentials or switch CALENDAR_BACKEND=synthetic."
                ),
                retryable=False,
            )

    events = get_family_store().list_calendar_events(
        user_id.strip(), start_iso=start_iso, end_iso=end_iso
    )
    return {
        "status": "ok",
        "backend": "synthetic",
        "count": len(events),
        "events": events,
    }
