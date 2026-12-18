"""Observability & Audit ADK Plugin: OpenTelemetry distributed spans + Intent vs. Outcome logging.

Records explicit INTENT logs before every agent/model/tool step and paired OUTCOME logs
afterward, correlating both by `action_id` and OpenTelemetry `trace_id`/`span_id`, with
automatic PII redaction and persistent audit trail recording.
"""

from __future__ import annotations

import time
import uuid
from typing import Any

from travel_concierge.memory.vector_memory_store import PersistentFamilyStore, get_family_store
from travel_concierge.observability.logging import get_logger
from travel_concierge.observability.pii_redaction import PiiRedactor, get_pii_redactor
from travel_concierge.observability.tracing import (
    OTEL_AVAILABLE,
    current_trace_context,
    get_tracer,
)
from travel_concierge.tools.errors import build_guided_error

try:
    from google.adk.plugins.base_plugin import BasePlugin
except ImportError:  # pragma: no cover - allows isolated import checks without google-adk

    class BasePlugin:  # type: ignore[no-redef]
        def __init__(self, name: str) -> None:
            self.name = name


if OTEL_AVAILABLE:
    from opentelemetry import context as otel_context
    from opentelemetry import trace as otel_trace
    from opentelemetry.trace import Status, StatusCode
else:  # pragma: no cover
    otel_context = None  # type: ignore[assignment]
    otel_trace = None  # type: ignore[assignment]
    Status = None  # type: ignore[assignment]
    StatusCode = None  # type: ignore[assignment]

logger = get_logger(__name__)


class ObservabilityAndAuditPlugin(BasePlugin):
    """ADK BasePlugin capturing distributed OTel spans and Intent-vs-Outcome audit trails."""

    def __init__(
        self,
        *,
        name: str = "observability_and_audit_plugin",
        store: PersistentFamilyStore | None = None,
        redactor: PiiRedactor | None = None,
        persist_audit_trail: bool = True,
    ) -> None:
        super().__init__(name=name)
        self._store = store
        self._redactor = redactor or get_pii_redactor()
        self._persist_audit_trail = persist_audit_trail
        self._active_spans: dict[str, tuple[Any, Any, float, str]] = {}
        self._tool_intents: dict[str, dict[str, Any]] = {}

    @property
    def store(self) -> PersistentFamilyStore:
        return self._store if self._store is not None else get_family_store()

    def _start_managed_span(
        self, key: str, span_name: str, attributes: dict[str, Any]
    ) -> str:
        action_id = f"act-{uuid.uuid4().hex[:10]}"
        started_at = time.perf_counter()
        if OTEL_AVAILABLE and otel_trace is not None and otel_context is not None:
            tracer = get_tracer("travel_concierge.plugin")
            if tracer is not None:
                clean_attrs = {
                    k: (
                        self._redactor.redact_text(v)
                        if isinstance(v, str)
                        else v
                    )
                    for k, v in attributes.items()
                    if v is not None
                }
                span = tracer.start_span(span_name, attributes=clean_attrs)
                ctx = otel_trace.set_span_in_context(span)
                token = otel_context.attach(ctx)
                self._active_spans[key] = (span, token, started_at, action_id)
                return action_id
        self._active_spans[key] = (None, None, started_at, action_id)
        return action_id

    def _end_managed_span(
        self,
        key: str,
        *,
        attributes: dict[str, Any] | None = None,
        error: Exception | None = None,
    ) -> tuple[float, str]:
        entry = self._active_spans.pop(key, None)
        if entry is None:
            return 0.0, f"act-{uuid.uuid4().hex[:10]}"

        span, token, started_at, action_id = entry
        latency_ms = round((time.perf_counter() - started_at) * 1000.0, 2)
        if span is not None:
            if attributes:
                for attr_k, attr_v in attributes.items():
                    if attr_v is not None:
                        val = (
                            self._redactor.redact_text(attr_v)
                            if isinstance(attr_v, str)
                            else attr_v
                        )
                        span.set_attribute(attr_k, val)
            span.set_attribute("concierge.latency_ms", latency_ms)
            if error is not None and Status is not None and StatusCode is not None:
                span.set_status(Status(StatusCode.ERROR, str(error)))
                span.record_exception(error)
            span.end()
        if token is not None and otel_context is not None:
            otel_context.detach(token)
        return latency_ms, action_id

    @staticmethod
    def _invocation_key(ctx: Any, prefix: str) -> str:
        inv_id = getattr(ctx, "invocation_id", None) or str(id(ctx))
        return f"{prefix}:{inv_id}"

    # ------------------------------------------------------------------
    # Run-Level Distributed Root Span (Query -> Answer)
    # ------------------------------------------------------------------
    async def before_run_callback(self, *, invocation_context: Any) -> Any:
        session = getattr(invocation_context, "session", None)
        session_id = getattr(session, "id", "unknown")
        user_id = getattr(session, "user_id", "unknown")
        key = self._invocation_key(invocation_context, "run")
        action_id = self._start_managed_span(
            key,
            "concierge.request",
            {
                "concierge.session_id": session_id,
                "concierge.user_id": user_id,
                "gen_ai.system": "google_adk",
            },
        )
        logger.info(
            "run_intent_started",
            phase="INTENT",
            action_id=action_id,
            session_id=session_id,
            user_id=user_id,
        )
        return None

    async def after_run_callback(self, *, invocation_context: Any) -> None:
        key = self._invocation_key(invocation_context, "run")
        latency_ms, action_id = self._end_managed_span(key, attributes={"concierge.phase": "OUTCOME"})
        logger.info(
            "run_outcome_completed",
            phase="OUTCOME",
            action_id=action_id,
            latency_ms=latency_ms,
        )

    # ------------------------------------------------------------------
    # Agent-Level Spans & Intent/Outcome Logging
    # ------------------------------------------------------------------
    async def before_agent_callback(self, *, agent: Any, callback_context: Any) -> Any:
        agent_name = getattr(agent, "name", "unknown_agent")
        model_name = str(getattr(agent, "model", "inherited"))
        key = f"{self._invocation_key(callback_context, 'agent')}:{agent_name}"
        action_id = self._start_managed_span(
            key,
            f"agent.{agent_name}",
            {
                "gen_ai.agent.name": agent_name,
                "gen_ai.request.model": model_name,
                "concierge.phase": "INTENT",
            },
        )
        logger.info(
            "agent_intent",
            phase="INTENT",
            action_id=action_id,
            agent_name=agent_name,
            model_name=model_name,
        )
        return None

    async def after_agent_callback(self, *, agent: Any, callback_context: Any) -> Any:
        agent_name = getattr(agent, "name", "unknown_agent")
        key = f"{self._invocation_key(callback_context, 'agent')}:{agent_name}"
        latency_ms, action_id = self._end_managed_span(key, attributes={"concierge.phase": "OUTCOME"})
        logger.info(
            "agent_outcome",
            phase="OUTCOME",
            action_id=action_id,
            agent_name=agent_name,
            latency_ms=latency_ms,
        )
        return None

    # ------------------------------------------------------------------
    # Model-Level Spans & Token Usage Capture
    # ------------------------------------------------------------------
    async def before_model_callback(self, *, callback_context: Any, llm_request: Any) -> Any:
        agent_name = getattr(callback_context, "agent_name", "unknown_agent")
        model_name = str(getattr(llm_request, "model", "unknown_model"))
        key = f"{self._invocation_key(callback_context, 'model')}:{agent_name}"
        action_id = self._start_managed_span(
            key,
            "llm.generate_content",
            {
                "gen_ai.agent.name": agent_name,
                "gen_ai.request.model": model_name,
                "concierge.phase": "INTENT",
            },
        )
        logger.info(
            "model_call_intent",
            phase="INTENT",
            action_id=action_id,
            agent_name=agent_name,
            model_name=model_name,
        )
        return None

    async def after_model_callback(self, *, callback_context: Any, llm_response: Any) -> Any:
        agent_name = getattr(callback_context, "agent_name", "unknown_agent")
        key = f"{self._invocation_key(callback_context, 'model')}:{agent_name}"
        usage = getattr(llm_response, "usage_metadata", None)
        input_tokens = getattr(usage, "prompt_token_count", None) if usage else None
        output_tokens = getattr(usage, "candidates_token_count", None) if usage else None
        latency_ms, action_id = self._end_managed_span(
            key,
            attributes={
                "gen_ai.usage.input_tokens": input_tokens,
                "gen_ai.usage.output_tokens": output_tokens,
                "concierge.phase": "OUTCOME",
            },
        )
        logger.info(
            "model_call_outcome",
            phase="OUTCOME",
            action_id=action_id,
            agent_name=agent_name,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            latency_ms=latency_ms,
        )
        return None

    # ------------------------------------------------------------------
    # Tool-Level Explicit Intent vs. Outcome Capture + Error Net
    # ------------------------------------------------------------------
    async def before_tool_callback(
        self, *, tool: Any, tool_args: dict[str, Any], tool_context: Any
    ) -> dict[str, Any] | None:
        tool_name = getattr(tool, "name", str(tool))
        agent_name = getattr(tool_context, "agent_name", "unknown_agent")
        call_id = getattr(tool_context, "function_call_id", None) or uuid.uuid4().hex[:8]
        key = f"tool:{agent_name}:{tool_name}:{call_id}"

        scrubbed_args = self._redactor.redact_payload(tool_args)
        action_id = self._start_managed_span(
            key,
            f"tool.{tool_name}",
            {
                "gen_ai.agent.name": agent_name,
                "gen_ai.tool.name": tool_name,
                "concierge.phase": "INTENT",
            },
        )
        trace_ctx = current_trace_context()
        self._tool_intents[key] = {
            "action_id": action_id,
            "agent_name": agent_name,
            "tool_name": tool_name,
            "intended_args": scrubbed_args,
        }

        logger.info(
            "tool_action_intent",
            phase="INTENT",
            action_id=action_id,
            agent_name=agent_name,
            tool_name=tool_name,
            intended_args=scrubbed_args,
        )
        if self._persist_audit_trail:
            self.store.record_audit_event(
                action_id=action_id,
                phase="INTENT",
                agent_name=agent_name,
                tool_name=tool_name,
                status="pending",
                trace_id=trace_ctx["trace_id"],
                span_id=trace_ctx["span_id"],
                payload={"intended_args": scrubbed_args},
            )
        return None

    async def after_tool_callback(
        self,
        *,
        tool: Any,
        tool_args: dict[str, Any],
        tool_context: Any,
        result: dict[str, Any],
    ) -> dict[str, Any] | None:
        tool_name = getattr(tool, "name", str(tool))
        agent_name = getattr(tool_context, "agent_name", "unknown_agent")
        call_id = getattr(tool_context, "function_call_id", None)
        key = self._resolve_tool_key(agent_name, tool_name, call_id)

        intent_snapshot = self._tool_intents.pop(key, {})
        outcome_status = str(result.get("status", "ok")) if isinstance(result, dict) else "ok"
        intent_matched_outcome = outcome_status in {"ok", "confirmed", "scheduled", "cancelled", "deleted"}
        scrubbed_result = self._redactor.redact_payload(result)
        trace_ctx = current_trace_context()

        latency_ms, action_id = self._end_managed_span(
            key,
            attributes={
                "concierge.phase": "OUTCOME",
                "concierge.outcome_status": outcome_status,
                "concierge.intent_matched_outcome": intent_matched_outcome,
            },
        )
        action_id = intent_snapshot.get("action_id", action_id)

        logger.info(
            "tool_action_outcome",
            phase="OUTCOME",
            action_id=action_id,
            agent_name=agent_name,
            tool_name=tool_name,
            intended_args=intent_snapshot.get("intended_args", {}),
            outcome_status=outcome_status,
            intent_matched_outcome=intent_matched_outcome,
            latency_ms=latency_ms,
        )
        if self._persist_audit_trail:
            self.store.record_audit_event(
                action_id=action_id,
                phase="OUTCOME",
                agent_name=agent_name,
                tool_name=tool_name,
                status=outcome_status,
                trace_id=trace_ctx["trace_id"],
                span_id=trace_ctx["span_id"],
                payload={
                    "intent_matched_outcome": intent_matched_outcome,
                    "latency_ms": latency_ms,
                    "result_summary": scrubbed_result,
                },
            )
        return None

    async def on_tool_error_callback(
        self,
        *,
        tool: Any,
        tool_args: dict[str, Any],
        tool_context: Any,
        error: Exception,
    ) -> dict[str, Any] | None:
        tool_name = getattr(tool, "name", str(tool))
        agent_name = getattr(tool_context, "agent_name", "unknown_agent")
        call_id = getattr(tool_context, "function_call_id", None)
        key = self._resolve_tool_key(agent_name, tool_name, call_id)
        intent_snapshot = self._tool_intents.pop(key, {})
        trace_ctx = current_trace_context()

        latency_ms, action_id = self._end_managed_span(
            key,
            attributes={"concierge.phase": "OUTCOME", "concierge.outcome_status": "error"},
            error=error,
        )
        action_id = intent_snapshot.get("action_id", action_id)
        logger.error(
            "tool_action_error_outcome",
            phase="OUTCOME",
            action_id=action_id,
            agent_name=agent_name,
            tool_name=tool_name,
            error_type=type(error).__name__,
            latency_ms=latency_ms,
        )
        if self._persist_audit_trail:
            self.store.record_audit_event(
                action_id=action_id,
                phase="OUTCOME",
                agent_name=agent_name,
                tool_name=tool_name,
                status="error",
                trace_id=trace_ctx["trace_id"],
                span_id=trace_ctx["span_id"],
                payload={"error_type": type(error).__name__, "error": str(error)},
            )

        return build_guided_error(
            error_code="UNEXPECTED_TOOL_EXECUTION_ERROR",
            message=f"Tool '{tool_name}' encountered an unexpected {type(error).__name__}.",
            recovery_instructions=(
                "Do not expose raw technical errors to the family. Verify your arguments, "
                "try an alternative search or check tool, or ask the user to confirm their inputs."
            ),
            retryable=True,
        )

    def _resolve_tool_key(self, agent_name: str, tool_name: str, call_id: str | None) -> str:
        if call_id:
            exact = f"tool:{agent_name}:{tool_name}:{call_id}"
            if exact in self._active_spans or exact in self._tool_intents:
                return exact
        prefix = f"tool:{agent_name}:{tool_name}:"
        for candidate in reversed(list(self._tool_intents.keys())):
            if candidate.startswith(prefix):
                return candidate
        return f"{prefix}{call_id or 'unknown'}"
