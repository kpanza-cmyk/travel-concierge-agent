"""Distributed tracing with OpenTelemetry and GenAI semantic conventions.

Links nested spans end-to-end across a user request:
  concierge.request -> agent.<name> -> llm.generate_content / tool.<name> / guardrail.check
Supports Google Cloud Trace, OTLP HTTP, and in-memory span export for unit tests.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from travel_concierge.config.settings import AppSettings, get_settings
from travel_concierge.observability.pii_redaction import get_pii_redactor

try:
    from opentelemetry import trace as otel_trace
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import (
        BatchSpanProcessor,
        SimpleSpanProcessor,
        SpanExporter,
    )
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
    from opentelemetry.trace import Span, Status, StatusCode, Tracer

    OTEL_AVAILABLE = True
except ImportError:  # pragma: no cover - fallback only if opentelemetry-sdk is absent
    OTEL_AVAILABLE = False
    otel_trace = None  # type: ignore[assignment]
    Resource = None  # type: ignore[assignment]
    TracerProvider = None  # type: ignore[assignment]
    BatchSpanProcessor = None  # type: ignore[assignment]
    SimpleSpanProcessor = None  # type: ignore[assignment]
    SpanExporter = Any  # type: ignore[assignment,misc]
    InMemorySpanExporter = None  # type: ignore[assignment]
    Span = Any  # type: ignore[assignment,misc]
    Status = None  # type: ignore[assignment]
    StatusCode = None  # type: ignore[assignment]
    Tracer = Any  # type: ignore[assignment,misc]


_CONFIGURED_PROVIDER: Any = None
_IN_MEMORY_EXPORTER: Any = None


def _build_exporter(settings: AppSettings) -> Any:
    if settings.enable_cloud_trace and settings.google_cloud_project:
        try:
            from opentelemetry.exporter.cloud_trace import (  # type: ignore[import-untyped]
                CloudTraceSpanExporter,
            )

            return CloudTraceSpanExporter(project_id=settings.google_cloud_project)
        except ImportError:
            pass

    if settings.otlp_endpoint:
        try:
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import (  # type: ignore[import-untyped]
                OTLPSpanExporter,
            )

            return OTLPSpanExporter(endpoint=settings.otlp_endpoint)
        except ImportError:
            pass

    return InMemorySpanExporter() if InMemorySpanExporter is not None else None


def configure_tracing(
    settings: AppSettings | None = None,
    *,
    exporter: Any | None = None,
    force_reconfigure: bool = False,
) -> Any:
    """Initialize the OpenTelemetry TracerProvider with PII-safe GenAI tracing."""
    global _CONFIGURED_PROVIDER, _IN_MEMORY_EXPORTER

    if not OTEL_AVAILABLE:
        return None
    if _CONFIGURED_PROVIDER is not None and not force_reconfigure:
        return _CONFIGURED_PROVIDER

    active_settings = settings or get_settings()
    resource = Resource.create(
        {
            "service.name": active_settings.app_name,
            "service.version": active_settings.app_version,
            "deployment.environment": active_settings.environment,
        }
    )
    provider = TracerProvider(resource=resource)
    active_exporter = exporter or _build_exporter(active_settings)

    if active_exporter is not None:
        if isinstance(active_exporter, InMemorySpanExporter):
            _IN_MEMORY_EXPORTER = active_exporter
            provider.add_span_processor(SimpleSpanProcessor(active_exporter))
        else:
            provider.add_span_processor(BatchSpanProcessor(active_exporter))

    _CONFIGURED_PROVIDER = provider
    otel_trace.set_tracer_provider(provider)
    return provider


def get_in_memory_span_exporter() -> Any:
    """Return the active InMemorySpanExporter (used in tests and offline diagnostics)."""
    return _IN_MEMORY_EXPORTER


def get_tracer(name: str = "travel_concierge") -> Any:
    """Return an OpenTelemetry tracer bound to the configured provider."""
    if not OTEL_AVAILABLE:
        return None
    if _CONFIGURED_PROVIDER is None:
        configure_tracing()
    return _CONFIGURED_PROVIDER.get_tracer(name)


def current_trace_context() -> dict[str, str]:
    """Return current W3C hex trace_id and span_id for structured log correlation."""
    if not OTEL_AVAILABLE:
        return {"trace_id": "", "span_id": ""}
    span = otel_trace.get_current_span()
    if span is None:
        return {"trace_id": "", "span_id": ""}
    ctx = span.get_span_context()
    if not ctx or not ctx.is_valid:
        return {"trace_id": "", "span_id": ""}
    return {
        "trace_id": format(ctx.trace_id, "032x"),
        "span_id": format(ctx.span_id, "016x"),
    }


def _sanitize_span_attributes(attributes: dict[str, Any]) -> dict[str, Any]:
    redactor = get_pii_redactor()
    clean: dict[str, Any] = {}
    for key, value in attributes.items():
        if value is None:
            continue
        if isinstance(value, str):
            clean[key] = redactor.redact_text(value)
        elif isinstance(value, (bool, int, float)):
            clean[key] = value
        else:
            clean[key] = redactor.redact_text(str(value))
    return clean


@contextmanager
def start_span(
    name: str,
    *,
    attributes: dict[str, Any] | None = None,
    tracer_name: str = "travel_concierge",
) -> Iterator[Any]:
    """Context manager creating a child OpenTelemetry span with scrubbed attributes."""
    tracer = get_tracer(tracer_name)
    if tracer is None:
        yield None
        return

    safe_attrs = _sanitize_span_attributes(attributes or {})
    with tracer.start_as_current_span(name, attributes=safe_attrs) as span:
        try:
            yield span
        except Exception as exc:
            if Status is not None and StatusCode is not None:
                span.set_status(Status(StatusCode.ERROR, str(exc)))
            span.record_exception(exc)
            raise
