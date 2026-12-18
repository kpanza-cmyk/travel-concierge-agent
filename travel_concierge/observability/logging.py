"""Structured JSON logging with automatic PII redaction and OpenTelemetry correlation.

Produces Cloud Logging–compatible JSON records with severity, UTC ISO timestamp,
trace_id/span_id correlation, and structured event fields. Never uses raw print().
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timezone
from typing import Any, TextIO

from travel_concierge.config.settings import AppSettings, get_settings
from travel_concierge.observability.pii_redaction import get_pii_redactor
from travel_concierge.observability.tracing import current_trace_context

try:
    import structlog

    STRUCTLOG_AVAILABLE = True
except ImportError:  # pragma: no cover - fallback only if structlog is absent
    STRUCTLOG_AVAILABLE = False
    structlog = None  # type: ignore[assignment]


def _inject_trace_and_severity(
    _logger: Any, method_name: str, event_dict: dict[str, Any]
) -> dict[str, Any]:
    """Attach Cloud Logging severity and active OpenTelemetry trace/span IDs."""
    event_dict["severity"] = method_name.upper()
    event_dict.setdefault("timestamp", datetime.now(timezone.utc).isoformat())
    trace_ctx = current_trace_context()
    if trace_ctx["trace_id"]:
        event_dict["trace_id"] = trace_ctx["trace_id"]
        event_dict["span_id"] = trace_ctx["span_id"]
    return event_dict


def _redact_pii_processor(
    _logger: Any, _method_name: str, event_dict: dict[str, Any]
) -> dict[str, Any]:
    """Scrub PII from every field of every structured log record before emission."""
    redactor = get_pii_redactor()
    return redactor.redact_payload(event_dict)


class _StdlibJsonFormatter(logging.Formatter):
    """Fallback JSON formatter matching the exact structlog Cloud Logging schema."""

    def format(self, record: logging.LogRecord) -> str:
        redactor = get_pii_redactor()
        payload: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "severity": record.levelname,
            "logger": record.name,
            "event": record.getMessage(),
        }
        trace_ctx = current_trace_context()
        if trace_ctx["trace_id"]:
            payload["trace_id"] = trace_ctx["trace_id"]
            payload["span_id"] = trace_ctx["span_id"]

        extra_fields = getattr(record, "structured_fields", None)
        if isinstance(extra_fields, dict):
            payload.update(extra_fields)

        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)

        scrubbed = redactor.redact_payload(payload)
        return json.dumps(scrubbed, ensure_ascii=False, default=str)


class StructuredLoggerAdapter:
    """Uniform structured logging API delegating to structlog when available."""

    def __init__(self, name: str) -> None:
        self._name = name
        self._stdlib_logger = logging.getLogger(name)
        self._struct_logger = structlog.get_logger(name) if STRUCTLOG_AVAILABLE else None

    def _emit(self, level: str, event: str, **kwargs: Any) -> None:
        if self._struct_logger is not None:
            getattr(self._struct_logger, level)(event, **kwargs)
            return
        log_fn = getattr(self._stdlib_logger, level)
        log_fn(event, extra={"structured_fields": kwargs})

    def debug(self, event: str, **kwargs: Any) -> None:
        self._emit("debug", event, **kwargs)

    def info(self, event: str, **kwargs: Any) -> None:
        self._emit("info", event, **kwargs)

    def warning(self, event: str, **kwargs: Any) -> None:
        self._emit("warning", event, **kwargs)

    def error(self, event: str, **kwargs: Any) -> None:
        self._emit("error", event, **kwargs)

    def exception(self, event: str, **kwargs: Any) -> None:
        self._emit("exception", event, **kwargs)


def configure_logging(
    settings: AppSettings | None = None,
    *,
    stream: TextIO | None = None,
) -> None:
    """Configure application-wide structured JSON logging with PII scrubbing."""
    active_settings = settings or get_settings()
    level = getattr(logging, active_settings.log_level.upper(), logging.INFO)
    target_stream = stream or sys.stdout

    root_logger = logging.getLogger()
    root_logger.setLevel(level)
    root_logger.handlers.clear()

    handler = logging.StreamHandler(target_stream)
    handler.setLevel(level)
    if STRUCTLOG_AVAILABLE:
        handler.setFormatter(logging.Formatter("%(message)s"))
    else:
        handler.setFormatter(_StdlibJsonFormatter())
    root_logger.addHandler(handler)

    if STRUCTLOG_AVAILABLE:
        structlog.configure(
            processors=[
                structlog.contextvars.merge_contextvars,
                structlog.stdlib.add_logger_name,
                _inject_trace_and_severity,
                _redact_pii_processor,
                structlog.processors.format_exc_info,
                structlog.processors.JSONRenderer(ensure_ascii=False),
            ],
            logger_factory=structlog.stdlib.LoggerFactory(),
            wrapper_class=structlog.make_filtering_bound_logger(level),
            cache_logger_on_first_use=False,
        )


def get_logger(name: str = "travel_concierge") -> StructuredLoggerAdapter:
    """Return a structured JSON logger with automatic PII redaction and trace IDs."""
    return StructuredLoggerAdapter(name)
