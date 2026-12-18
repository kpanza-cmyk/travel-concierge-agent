"""Interactive bilingual CLI for the Family Travel Concierge with HITL confirmation handling."""

from __future__ import annotations

import asyncio
import sys
from typing import Any

from travel_concierge.agent import create_runner
from travel_concierge.config.settings import get_settings
from travel_concierge.observability.logging import get_logger

logger = get_logger(__name__)


async def _handle_turn(
    runner: Any, *, user_id: str, session_id: str, message: Any
) -> None:
    from google.genai import types

    pending_confirmations: list[tuple[str, Any]] = []
    async for event in runner.run_async(
        user_id=user_id, session_id=session_id, new_message=message
    ):
        if event.content and event.content.parts:
            for part in event.content.parts:
                if getattr(part, "text", None):
                    sys.stdout.write(f"\n[{event.author}] {part.text}\n")
                    sys.stdout.flush()

        actions = getattr(event, "actions", None)
        requested = getattr(actions, "requested_tool_confirmations", None) if actions else None
        if requested:
            for call_id, confirmation in requested.items():
                pending_confirmations.append((call_id, confirmation))

    for call_id, confirmation in pending_confirmations:
        hint = getattr(confirmation, "hint", "Confirm high-stakes action?")
        sys.stdout.write(f"\n[HITL CONFIRMATION REQUIRED] {hint}\nApprove? [y/N]: ")
        sys.stdout.flush()
        answer = input().strip().lower()
        approved = answer in {"y", "yes", "s", "sim"}
        resume_msg = types.Content(
            role="user",
            parts=[
                types.Part(
                    function_response=types.FunctionResponse(
                        id=call_id,
                        name="adk_request_confirmation",
                        response={"confirmed": approved},
                    )
                )
            ],
        )
        await _handle_turn(
            runner, user_id=user_id, session_id=session_id, message=resume_msg
        )


async def run_interactive_session(user_id: str = "family_demo") -> None:
    """Start an interactive persistent CLI session with the Family Travel Concierge."""
    from google.genai import types

    settings = get_settings()
    runner = create_runner(settings)
    session = await runner.session_service.create_session(
        app_name=settings.app_name, user_id=user_id
    )
    logger.info("interactive_cli_started", user_id=user_id, session_id=session.id)
    sys.stdout.write(
        "FamiliaGo — Family Travel Concierge (PT-BR / EN-US). Type 'exit' to quit.\n"
    )
    sys.stdout.flush()

    try:
        while True:
            sys.stdout.write("\nYou> ")
            sys.stdout.flush()
            user_input = input().strip()
            if not user_input or user_input.lower() in {"exit", "quit", "sair"}:
                break
            msg = types.Content(role="user", parts=[types.Part(text=user_input)])
            await _handle_turn(
                runner, user_id=user_id, session_id=session.id, message=msg
            )
    finally:
        await runner.close()


def main() -> None:
    """CLI entrypoint registered in pyproject.toml."""
    asyncio.run(run_interactive_session())


if __name__ == "__main__":
    main()
