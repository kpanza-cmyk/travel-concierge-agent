"""Family Travel Concierge Agent package built with Google ADK."""

from __future__ import annotations

from typing import Any

__version__ = "1.0.0"
__all__ = ["__version__", "agent", "app", "root_agent"]


def __getattr__(name: str) -> Any:
    """Lazily expose ADK discovery symbols (`agent`, `app`, `root_agent`)."""
    if name in {"agent", "app", "root_agent"}:
        from travel_concierge import agent as agent_module

        if name == "agent":
            return agent_module
        return getattr(agent_module, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
