"""Guided error handling helpers returning actionable recovery instructions to the LLM.

Tools never crash with raw stack traces; instead, validation and domain failures return
a strict ToolErrorResponse dict guiding the LLM on how to correct arguments or ask the user.
"""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from travel_concierge.observability.logging import get_logger
from travel_concierge.schemas.models import ToolErrorResponse

logger = get_logger(__name__)


def build_guided_error(
    *,
    error_code: str,
    message: str,
    recovery_instructions: str,
    suggested_next_tool: str | None = None,
    retryable: bool = True,
    invalid_fields: list[str] | None = None,
) -> dict[str, Any]:
    """Construct a schema-validated guided error dictionary for LLM tool recovery."""
    payload = ToolErrorResponse(
        error_code=error_code,
        message=message,
        recovery_instructions=recovery_instructions,
        suggested_next_tool=suggested_next_tool,
        retryable=retryable,
        invalid_fields=invalid_fields or [],
    )
    logger.warning(
        "tool_guided_error_returned",
        error_code=payload.error_code,
        suggested_next_tool=payload.suggested_next_tool,
        retryable=payload.retryable,
        invalid_fields=payload.invalid_fields,
    )
    return payload.model_dump(mode="json")


def validation_error_to_guided_response(
    exc: ValidationError,
    *,
    tool_name: str,
    recovery_hint: str,
    suggested_next_tool: str | None = None,
) -> dict[str, Any]:
    """Convert a Pydantic ValidationError into structured, actionable LLM recovery instructions."""
    invalid_fields: list[str] = []
    details: list[str] = []
    for err in exc.errors():
        loc = ".".join(str(part) for part in err.get("loc", ())) or "input"
        invalid_fields.append(loc)
        details.append(f"{loc}: {err.get('msg', 'invalid value')}")

    summary = "; ".join(details)
    return build_guided_error(
        error_code="INVALID_TOOL_ARGUMENTS",
        message=f"Validation failed for '{tool_name}': {summary}",
        recovery_instructions=(
            f"Fix the invalid field(s) ({', '.join(invalid_fields)}) and retry '{tool_name}'. "
            f"{recovery_hint}"
        ),
        suggested_next_tool=suggested_next_tool or tool_name,
        retryable=True,
        invalid_fields=invalid_fields,
    )
