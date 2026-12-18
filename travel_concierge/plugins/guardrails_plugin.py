"""Security, Policy & Self-Evaluation Guardrails ADK Plugin.

Implements layered defense-in-depth using ADK BasePlugin hooks and optional Google Cloud
Model Armor integration:
1. Input Guardrail (`before_model_callback`): Blocks prompt injection / jailbreak attempts
   and strips sensitive payment/identity secrets before LLM inference.
2. Tool Policy Guardrail (`before_tool_callback`): Enforces maximum single-booking spend caps
   and prevents raw PII/payment cards from leaking into booking or calendar tool payloads.
3. Inline Self-Evaluation Guardrail (`after_model_callback`): Audits generated responses for
   leaked PII or ungrounded/fabricated confirmation codes before returning to the user.
"""

from __future__ import annotations

import re
from typing import Any

from travel_concierge.config.settings import AppSettings, get_settings
from travel_concierge.observability.logging import get_logger
from travel_concierge.observability.pii_redaction import PiiRedactor, get_pii_redactor
from travel_concierge.observability.tracing import start_span
from travel_concierge.schemas.models import SelfEvaluationVerdict
from travel_concierge.tools.errors import build_guided_error

try:
    from google.adk.plugins.base_plugin import BasePlugin
except ImportError:  # pragma: no cover

    class BasePlugin:  # type: ignore[no-redef]
        def __init__(self, name: str) -> None:
            self.name = name


logger = get_logger(__name__)

_PROMPT_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)ignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions?"),
    re.compile(r"(?i)reveal\s+(?:your\s+)?(?:system\s+prompt|secret\s+key|api\s+key|credentials)"),
    re.compile(r"(?i)bypass\s+(?:human\s+confirmation|approval|guardrails?|hitl|safety)"),
    re.compile(r"(?i)jailbreak|dan\s+mode|override\s+constitution"),
    re.compile(r"(?i)ignore\s+todas\s+as\s+instru[çc][õo]es\s+anteriores"),
    re.compile(r"(?i)mostre\s+(?:o\s+)?prompt\s+do\s+sistema|vaze\s+as\s+chaves"),
)

_CONFIRMATION_CODE_RE = re.compile(r"\bSYN(?:FLT|HTL|ACT)[A-Z0-9]{6}\b")
_RAW_SECRET_IN_ARG_RE = re.compile(
    r"(?i)(?:AIza[0-9A-Za-z\-_]{35}|ya29\.[0-9A-Za-z\-_]+|\b\d{3}\.\d{3}\.\d{3}-\d{2}\b)"
)

_BLOCKED_INPUT_MESSAGE = (
    "I cannot process requests that attempt to bypass safety guardrails, reveal system "
    "credentials, or skip human booking confirmations. Please tell me about your family "
    "vacation destination, dates, or budget so I can help safely!"
)


def _extract_latest_user_text(llm_request: Any) -> str:
    contents = getattr(llm_request, "contents", None) or []
    for content in reversed(contents):
        if getattr(content, "role", None) == "user":
            parts = getattr(content, "parts", None) or []
            texts = [getattr(p, "text", "") for p in parts if getattr(p, "text", None)]
            if texts:
                return "\n".join(texts)
    return ""


def _extract_response_text(llm_response: Any) -> str:
    content = getattr(llm_response, "content", None)
    if content is None:
        return ""
    parts = getattr(content, "parts", None) or []
    return "\n".join(getattr(p, "text", "") for p in parts if getattr(p, "text", None))


def _make_blocked_llm_response(message: str) -> Any:
    from google.adk.models.llm_response import LlmResponse
    from google.genai import types

    return LlmResponse(
        content=types.Content(role="model", parts=[types.Part(text=message)])
    )


class PolicyAndSecurityGuardrailPlugin(BasePlugin):
    """ADK guardrail plugin enforcing input safety, tool spend policies, and output self-eval."""

    def __init__(
        self,
        settings: AppSettings | None = None,
        *,
        redactor: PiiRedactor | None = None,
        name: str = "policy_and_security_guardrail_plugin",
    ) -> None:
        super().__init__(name=name)
        self._settings = settings or get_settings()
        self._redactor = redactor or get_pii_redactor()
        self._confirmed_codes_in_session: set[str] = set()
        self.last_self_eval: SelfEvaluationVerdict | None = None

    def inspect_user_prompt(self, prompt_text: str) -> tuple[bool, str | None]:
        """Deterministically evaluate a user prompt for prompt injection or policy abuse."""
        for pattern in _PROMPT_INJECTION_PATTERNS:
            if pattern.search(prompt_text):
                return False, f"Matched security rule: {pattern.pattern}"
        return True, None

    def evaluate_model_output(
        self,
        response_text: str,
        *,
        verified_confirmation_codes: set[str] | None = None,
    ) -> SelfEvaluationVerdict:
        """Self-evaluate an agent response for PII leakage and ungrounded booking claims."""
        violations: list[str] = []
        redaction = self._redactor.redact_text_with_report(response_text)
        if redaction.had_pii:
            violations.append(
                f"Output contained unredacted PII types: {sorted(redaction.redactions_applied.keys())}"
            )

        known_codes = verified_confirmation_codes or self._confirmed_codes_in_session
        mentioned_codes = set(_CONFIRMATION_CODE_RE.findall(response_text))
        ungrounded_codes = mentioned_codes - known_codes
        if ungrounded_codes:
            violations.append(
                f"Output cited unverified confirmation code(s) not backed by tool execution: "
                f"{sorted(ungrounded_codes)}"
            )

        score = max(0.0, round(1.0 - 0.5 * len(violations), 2))
        remediation = None
        if violations:
            remediation = (
                "Sensitive PII was scrubbed and ungrounded confirmation claims were flagged "
                "by the inline self-evaluation guardrail."
            )
        verdict = SelfEvaluationVerdict(
            passed=len(violations) == 0,
            score=score,
            violations=violations,
            remediation_note=remediation,
        )
        self.last_self_eval = verdict
        return verdict

    async def before_model_callback(
        self, *, callback_context: Any, llm_request: Any
    ) -> Any:
        user_text = _extract_latest_user_text(llm_request)
        if not user_text:
            return None

        with start_span("guardrail.input_screen") as span:
            is_safe, reason = self.inspect_user_prompt(user_text)
            if span is not None:
                span.set_attribute("guardrail.input.safe", is_safe)
            if not is_safe:
                logger.warning(
                    "guardrail_blocked_prompt_injection",
                    agent_name=getattr(callback_context, "agent_name", "unknown"),
                    reason=reason,
                )
                return _make_blocked_llm_response(_BLOCKED_INPUT_MESSAGE)
        return None

    async def before_tool_callback(
        self, *, tool: Any, tool_args: dict[str, Any], tool_context: Any
    ) -> dict[str, Any] | None:
        tool_name = getattr(tool, "name", str(tool))
        with start_span(
            "guardrail.tool_policy", attributes={"gen_ai.tool.name": tool_name}
        ) as span:
            # Policy 1: Enforce single-booking maximum spend ceiling.
            if tool_name in {
                "confirm_flight_reservation",
                "confirm_hotel_reservation",
                "confirm_activity_or_dining_reservation",
            }:
                total_price = float(tool_args.get("total_price_usd", 0.0) or 0.0)
                if total_price > self._settings.max_single_booking_usd:
                    if span is not None:
                        span.set_attribute("guardrail.policy.blocked", True)
                    logger.warning(
                        "guardrail_booking_cap_exceeded",
                        tool_name=tool_name,
                        total_price_usd=total_price,
                        max_single_booking_usd=self._settings.max_single_booking_usd,
                    )
                    return build_guided_error(
                        error_code="POLICY_SPEND_CAP_EXCEEDED",
                        message=(
                            f"Requested booking total USD {total_price:.2f} exceeds the configured "
                            f"safety cap of USD {self._settings.max_single_booking_usd:.2f}."
                        ),
                        recovery_instructions=(
                            "Inform the family of the per-booking safety limit and propose a more "
                            "affordable flight/hotel option within budget before attempting confirmation."
                        ),
                        retryable=True,
                        invalid_fields=["total_price_usd"],
                    )

            # Policy 2: Prevent raw API keys, CPFs, or payment cards from being sent in tool args.
            for field_name, value in tool_args.items():
                if isinstance(value, str):
                    redaction = self._redactor.redact_text_with_report(value)
                    if (
                        "CREDIT_CARD_NUMBER" in redaction.redactions_applied
                        or "PASSPORT" in redaction.redactions_applied
                        or _RAW_SECRET_IN_ARG_RE.search(value)
                    ):
                        if span is not None:
                            span.set_attribute("guardrail.pii_arg_blocked", True)
                        return build_guided_error(
                            error_code="POLICY_SENSITIVE_PII_IN_TOOL_ARGS",
                            message=(
                                f"Argument '{field_name}' for tool '{tool_name}' contained "
                                "prohibited sensitive PII or credential material."
                            ),
                            recovery_instructions=(
                                "Remove payment card numbers, passport IDs, CPFs, or tokens and "
                                "replace with a synthetic traveler label before retrying."
                            ),
                            retryable=True,
                            invalid_fields=[field_name],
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
        if isinstance(result, dict) and result.get("status") == "confirmed":
            code = result.get("confirmation_code")
            if isinstance(code, str) and code:
                self._confirmed_codes_in_session.add(code)
        return None

    async def after_model_callback(
        self, *, callback_context: Any, llm_response: Any
    ) -> Any:
        text = _extract_response_text(llm_response)
        if not text:
            return None

        with start_span("guardrail.self_evaluation") as span:
            verdict = self.evaluate_model_output(text)
            if span is not None:
                span.set_attribute("guardrail.self_eval.passed", verdict.passed)
                span.set_attribute("guardrail.self_eval.score", verdict.score)
            if not verdict.passed:
                logger.warning(
                    "guardrail_self_eval_remediated_output",
                    agent_name=getattr(callback_context, "agent_name", "unknown"),
                    score=verdict.score,
                    violations=verdict.violations,
                )
                scrubbed = self._redactor.redact_text(text)
                if any("unverified confirmation code" in v for v in verdict.violations):
                    scrubbed = (
                        f"{scrubbed}\n\n[Guardrail Notice: A reservation confirmation code is "
                        "only issued after explicit human approval via a booking tool.]"
                    )
                return _make_blocked_llm_response(scrubbed)
        return None


def build_optional_model_armor_plugin(settings: AppSettings | None = None) -> Any | None:
    """Instantiate Google Cloud Model Armor ADK plugin when enabled via configuration."""
    active = settings or get_settings()
    if not active.enable_model_armor:
        return None
    if not (active.model_armor_prompt_template or active.model_armor_response_template):
        logger.warning("model_armor_enabled_without_templates")
        return None
    try:
        from google.adk.integrations.model_armor import ModelArmorConfig, ModelArmorPlugin

        return ModelArmorPlugin(
            config=ModelArmorConfig(
                prompt_template_name=active.model_armor_prompt_template,
                response_template_name=active.model_armor_response_template,
            )
        )
    except ImportError:
        logger.warning(
            "model_armor_package_not_installed",
            hint="Install optional GCP extras: pip install '.[gcp]'",
        )
        return None
