"""Shared pytest fixtures for isolated SQLite persistence, HITL simulation, and OTel tracing."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from travel_concierge.config.settings import get_settings
from travel_concierge.memory.vector_memory_store import (
    PersistentFamilyStore,
    set_family_store_for_testing,
)
from travel_concierge.observability.tracing import OTEL_AVAILABLE, configure_tracing


@dataclass
class FakeToolConfirmation:
    """Minimal stand-in for google.adk.tools.tool_confirmation.ToolConfirmation."""

    confirmed: bool
    hint: str = ""
    payload: Any = None


class FakeToolContext:
    """Minimal stand-in for ADK ToolContext supporting HITL pause/approve/reject assertions."""

    def __init__(
        self,
        *,
        agent_name: str = "reservation_specialist_agent",
        function_call_id: str = "fc-test-001",
        confirmed: bool | None = None,
    ) -> None:
        self.agent_name = agent_name
        self.function_call_id = function_call_id
        self.tool_confirmation = (
            None if confirmed is None else FakeToolConfirmation(confirmed=confirmed)
        )
        self.requested_confirmations: list[dict[str, Any]] = []

    def request_confirmation(
        self, *, hint: str | None = None, payload: Any | None = None
    ) -> None:
        self.requested_confirmations.append({"hint": hint, "payload": payload})


@pytest.fixture
def isolated_family_store(tmp_path: Path):
    """Provide an isolated persistent SQLite store per test."""
    db_file = tmp_path / "test_family_memory.db"
    store = PersistentFamilyStore(db_file)
    set_family_store_for_testing(store)
    yield store
    store.close()
    set_family_store_for_testing(None)


@pytest.fixture(autouse=True)
def reset_cached_settings():
    """Ensure settings cache is clean across environment overrides."""
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def in_memory_otel_exporter():
    """Configure an isolated OpenTelemetry InMemorySpanExporter for span verification."""
    if not OTEL_AVAILABLE:
        pytest.skip("opentelemetry-sdk not installed")
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    exporter = InMemorySpanExporter()
    configure_tracing(exporter=exporter, force_reconfigure=True)
    yield exporter
    exporter.clear()
