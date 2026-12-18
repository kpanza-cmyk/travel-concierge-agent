"""Active PII redaction pipeline combining Google Cloud DLP and local deterministic scrubbers.

Used across BOTH the structured logging pipeline and the persistent memory/session
consolidation pipeline so sensitive traveler data (emails, phone numbers, credit cards,
passport IDs, Brazilian CPFs, US SSNs, and API tokens) is never persisted in cleartext.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Protocol

from travel_concierge.config.settings import AppSettings, get_settings

DEFAULT_DLP_INFO_TYPES: tuple[str, ...] = (
    "EMAIL_ADDRESS",
    "PHONE_NUMBER",
    "CREDIT_CARD_NUMBER",
    "PASSPORT",
    "BRAZIL_CPF_NUMBER",
    "US_SOCIAL_SECURITY_NUMBER",
    "STREET_ADDRESS",
)


class DlpClientProtocol(Protocol):
    """Subset of google.cloud.dlp_v2.DlpServiceClient used for deidentification."""

    def deidentify_content(self, request: dict[str, Any]) -> Any: ...


@dataclass(frozen=True)
class PiiRedactionResult:
    """Audit summary of PII scrubbing applied to a text payload."""

    redacted_text: str
    redactions_applied: dict[str, int] = field(default_factory=dict)
    used_cloud_dlp: bool = False

    @property
    def had_pii(self) -> bool:
        return sum(self.redactions_applied.values()) > 0 or self.used_cloud_dlp


def _passes_luhn(digits: str) -> bool:
    """Verify a candidate payment card number with the Luhn checksum."""
    if not (13 <= len(digits) <= 19) or not digits.isdigit():
        return False
    total = 0
    reverse_digits = digits[::-1]
    for idx, ch in enumerate(reverse_digits):
        val = int(ch)
        if idx % 2 == 1:
            val *= 2
            if val > 9:
                val -= 9
        total += val
    return total % 10 == 0


# Ordered from most specific to more general to prevent partial masking collisions.
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_CPF_RE = re.compile(r"\b\d{3}\.\d{3}\.\d{3}-\d{2}\b")
_SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_PASSPORT_RE = re.compile(
    r"(?i)\b(?:passport(?:\s*(?:no|num|number|#|:))?\s*[:#-]?\s*)([A-Z]{1,2}\d{6,9})\b"
)
_CARD_CANDIDATE_RE = re.compile(r"\b(?:\d[ -]*?){13,19}\b")
_PHONE_RE = re.compile(
    r"(?<!\w)(?:\+\d{1,3}[\s.-]?)?(?:\(\d{2,3}\)[\s.-]?|\d{2,3}[\s.-])\d{4,5}[\s.-]?\d{4}(?!\w)"
)
_SECRET_TOKEN_RE = re.compile(
    r"(?i)\b(?:AIza[0-9A-Za-z\-_]{35}|ya29\.[0-9A-Za-z\-_]+|sk-[A-Za-z0-9]{20,}|"
    r"ghp_[A-Za-z0-9]{30,}|Bearer\s+[A-Za-z0-9\-._~+/]+=*)\b"
)
_SENSITIVE_FIELD_KEYS = frozenset(
    {
        "password",
        "secret",
        "token",
        "api_key",
        "apikey",
        "authorization",
        "credit_card",
        "card_number",
        "cvv",
        "passport_number",
        "ssn",
        "cpf",
        "oauth_token",
        "refresh_token",
        "access_token",
    }
)


class PiiRedactor:
    """Hybrid PII redactor supporting Google Cloud DLP plus deterministic local scrubbing."""

    def __init__(
        self,
        settings: AppSettings | None = None,
        *,
        dlp_client: DlpClientProtocol | None = None,
        info_types: tuple[str, ...] = DEFAULT_DLP_INFO_TYPES,
    ) -> None:
        self._settings = settings or get_settings()
        self._dlp_client = dlp_client
        self._info_types = info_types

    def _get_dlp_client(self) -> DlpClientProtocol | None:
        if self._dlp_client is not None:
            return self._dlp_client
        if not (self._settings.enable_cloud_dlp and self._settings.google_cloud_project):
            return None
        try:
            from google.cloud import dlp_v2  # type: ignore[import-untyped]
        except ImportError:
            return None
        self._dlp_client = dlp_v2.DlpServiceClient()
        return self._dlp_client

    def _redact_via_cloud_dlp(self, text: str) -> str | None:
        client = self._get_dlp_client()
        if client is None or not self._settings.google_cloud_project:
            return None
        parent = (
            f"projects/{self._settings.google_cloud_project}"
            f"/locations/{self._settings.google_cloud_location}"
        )
        request = {
            "parent": parent,
            "inspect_config": {
                "info_types": [{"name": info_type} for info_type in self._info_types]
            },
            "deidentify_config": {
                "info_type_transformations": {
                    "transformations": [
                        {
                            "primitive_transformation": {
                                "replace_with_info_type_config": {}
                            }
                        }
                    ]
                }
            },
            "item": {"value": text},
        }
        try:
            response = client.deidentify_content(request=request)
            return str(response.item.value)
        except Exception:
            # Defense-in-depth: fall back to deterministic local redaction rather than leaking PII.
            return None

    def redact_text_with_report(self, text: str) -> PiiRedactionResult:
        """Scrub PII from text using Cloud DLP (when enabled) followed by local rules."""
        if not text:
            return PiiRedactionResult(redacted_text=text)

        working = text
        used_cloud_dlp = False
        dlp_result = self._redact_via_cloud_dlp(working)
        if dlp_result is not None:
            working = dlp_result
            used_cloud_dlp = True

        counts: dict[str, int] = {}

        def _count_sub(pattern: re.Pattern[str], replacement: str, label: str, src: str) -> str:
            new_text, n = pattern.subn(replacement, src)
            if n:
                counts[label] = counts.get(label, 0) + n
            return new_text

        working = _count_sub(_SECRET_TOKEN_RE, "[REDACTED_SECRET]", "SECRET_TOKEN", working)
        working = _count_sub(_EMAIL_RE, "[REDACTED_EMAIL]", "EMAIL_ADDRESS", working)
        working = _count_sub(_CPF_RE, "[REDACTED_CPF]", "BRAZIL_CPF_NUMBER", working)
        working = _count_sub(_SSN_RE, "[REDACTED_SSN]", "US_SOCIAL_SECURITY_NUMBER", working)

        def _mask_passport(match: re.Match[str]) -> str:
            counts["PASSPORT"] = counts.get("PASSPORT", 0) + 1
            prefix = match.group(0)[: -len(match.group(1))]
            return f"{prefix}[REDACTED_PASSPORT]"

        working = _PASSPORT_RE.sub(_mask_passport, working)

        def _mask_card(match: re.Match[str]) -> str:
            raw = match.group(0)
            digits = re.sub(r"\D", "", raw)
            if _passes_luhn(digits):
                counts["CREDIT_CARD_NUMBER"] = counts.get("CREDIT_CARD_NUMBER", 0) + 1
                return "[REDACTED_CREDIT_CARD]"
            return raw

        working = _CARD_CANDIDATE_RE.sub(_mask_card, working)
        working = _count_sub(_PHONE_RE, "[REDACTED_PHONE]", "PHONE_NUMBER", working)

        return PiiRedactionResult(
            redacted_text=working,
            redactions_applied=counts,
            used_cloud_dlp=used_cloud_dlp,
        )

    def redact_text(self, text: str) -> str:
        """Convenience helper returning only the scrubbed string."""
        return self.redact_text_with_report(text).redacted_text

    def redact_payload(self, payload: Any) -> Any:
        """Recursively scrub PII and sensitive keys across dicts, lists, tuples, and strings."""
        if isinstance(payload, str):
            return self.redact_text(payload)
        if isinstance(payload, dict):
            redacted_dict: dict[Any, Any] = {}
            for key, value in payload.items():
                key_lower = str(key).strip().lower()
                if key_lower in _SENSITIVE_FIELD_KEYS:
                    redacted_dict[key] = "[REDACTED_SENSITIVE_FIELD]"
                else:
                    redacted_dict[key] = self.redact_payload(value)
            return redacted_dict
        if isinstance(payload, list):
            return [self.redact_payload(item) for item in payload]
        if isinstance(payload, tuple):
            return tuple(self.redact_payload(item) for item in payload)
        return payload


@lru_cache(maxsize=1)
def get_pii_redactor() -> PiiRedactor:
    """Return the shared PiiRedactor instance."""
    return PiiRedactor()
