"""Tests verifying Category 4 (Observability & Tracing): JSON logs, Intent/Outcome, OTel, PII."""

from __future__ import annotations

import io
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.conftest import FakeToolContext
from travel_concierge.config.settings import AppSettings
from travel_concierge.observability.logging import configure_logging, get_logger
from travel_concierge.observability.pii_redaction import PiiRedactor
from travel_concierge.observability.tracing import OTEL_AVAILABLE, start_span
from travel_concierge.plugins.observability_plugin import ObservabilityAndAuditPlugin


def test_pii_redactor_scrubs_all_sensitive_patterns_and_supports_cloud_dlp():
    redactor = PiiRedactor(AppSettings(enable_cloud_dlp=False))
    raw = (
        "Email maria@example.com, phone +55 (11) 98765-4321, CPF 123.456.789-01, "
        "SSN 123-45-6789, passport BR1234567, card 4111-1111-1111-1111, "
        "token Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig"
    )
    report = redactor.redact_text_with_report(raw)
    assert report.had_pii is True
    for leaked in (
        "maria@example.com",
        "98765-4321",
        "123.456.789-01",
        "123-45-6789",
        "BR1234567",
        "4111-1111-1111-1111",
        "eyJhbGciOiJIUzI1NiJ9",
    ):
        assert leaked not in report.redacted_text

    # Cloud DLP integration path with mocked DlpServiceClient
    class FakeDlpClient:
        def deidentify_content(self, request):
            return SimpleNamespace(
                item=SimpleNamespace(value="[EMAIL_ADDRESS] scrubbed via Cloud DLP")
            )

    dlp_redactor = PiiRedactor(
        AppSettings(enable_cloud_dlp=True, google_cloud_project="demo-gcp-project"),
        dlp_client=FakeDlpClient(),
    )
    dlp_report = dlp_redactor.redact_text_with_report("alice@example.com")
    assert dlp_report.used_cloud_dlp is True
    assert "alice@example.com" not in dlp_report.redacted_text


def test_structured_json_logging_emits_valid_json_and_scrubs_pii():
    stream = io.StringIO()
    configure_logging(AppSettings(log_level="INFO"), stream=stream)
    logger = get_logger("test.structured")

    logger.info(
        "reservation_search_executed",
        user_id="family_01",
        contact="secret@example.com",
        api_key="super-secret-value",
    )

    lines = [line for line in stream.getvalue().splitlines() if line.strip()]
    assert len(lines) == 1
    parsed = json.loads(lines[0])
    assert parsed["event"] == "reservation_search_executed"
    assert parsed["severity"] == "INFO"
    assert parsed["contact"] == "[REDACTED_EMAIL]"
    assert parsed["api_key"] == "[REDACTED_SENSITIVE_FIELD]"


def test_no_raw_print_statements_in_runtime_package():
    package_root = Path(__file__).resolve().parent.parent / "travel_concierge"
    offenders: list[str] = []
    for py_file in package_root.rglob("*.py"):
        content = py_file.read_text(encoding="utf-8")
        for lineno, line in enumerate(content.splitlines(), start=1):
            stripped = line.strip()
            if stripped.startswith("print("):
                offenders.append(f"{py_file.name}:{lineno}")
    assert offenders == [], f"Found raw print() calls in runtime package: {offenders}"


@pytest.mark.asyncio
async def test_observability_plugin_captures_intent_vs_outcome_and_otel_spans(
    isolated_family_store, in_memory_otel_exporter
):
    plugin = ObservabilityAndAuditPlugin(store=isolated_family_store)
    inv_ctx = SimpleNamespace(
        invocation_id="inv-trace-1",
        session=SimpleNamespace(id="sess-trace-1", user_id="family_obs"),
    )
    agent = SimpleNamespace(name="reservation_specialist_agent", model="gemini-2.5-pro")
    tool = SimpleNamespace(name="search_family_flight_options")
    tool_ctx = FakeToolContext(agent_name="reservation_specialist_agent", function_call_id="fc-99")

    await plugin.before_run_callback(invocation_context=inv_ctx)
    await plugin.before_agent_callback(agent=agent, callback_context=inv_ctx)
    await plugin.before_tool_callback(
        tool=tool,
        tool_args={"origin_iata": "GRU", "contact_email": "alice@example.com"},
        tool_context=tool_ctx,
    )
    await plugin.after_tool_callback(
        tool=tool,
        tool_args={"origin_iata": "GRU"},
        tool_context=tool_ctx,
        result={"status": "ok", "options": [{"offer_id": "FLT-1"}]},
    )
    await plugin.after_agent_callback(agent=agent, callback_context=inv_ctx)
    await plugin.after_run_callback(invocation_context=inv_ctx)

    # Verify paired INTENT & OUTCOME records in persistent audit trail
    audit = isolated_family_store.list_audit_events()
    assert len(audit) == 2
    assert audit[0]["phase"] == "INTENT"
    assert audit[1]["phase"] == "OUTCOME"
    assert audit[0]["action_id"] == audit[1]["action_id"]
    assert audit[1]["payload"]["intent_matched_outcome"] is True
    assert "alice@example.com" not in json.dumps(audit)

    # Verify linked nested OpenTelemetry spans from query -> agent -> tool
    if OTEL_AVAILABLE:
        spans = in_memory_otel_exporter.get_finished_spans()
        names = [s.name for s in spans]
        assert "concierge.request" in names
        assert "agent.reservation_specialist_agent" in names
        assert "tool.search_family_flight_options" in names
        trace_ids = {s.context.trace_id for s in spans}
        assert len(trace_ids) == 1, "All spans in one request must share the same trace_id"


def test_start_span_helper_scrubs_pii_attributes(in_memory_otel_exporter):
    with start_span("custom.test", attributes={"user_note": "Reach bob@example.com"}) as span:
        assert span is not None
    finished = in_memory_otel_exporter.get_finished_spans()
    assert finished[-1].attributes["user_note"] == "Reach [REDACTED_EMAIL]"
