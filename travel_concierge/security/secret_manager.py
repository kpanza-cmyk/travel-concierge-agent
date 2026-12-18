"""Google Cloud Secret Manager provider with TTL caching and dev fallback.

Ensures zero hardcoded API keys or credentials in source code. In production,
all secrets are fetched from Google Cloud Secret Manager using Application
Default Credentials (ADC) bound to a least-privilege IAM service account.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Protocol

from travel_concierge.config.settings import AppSettings, get_settings


class SecretNotFoundError(RuntimeError):
    """Raised when a required secret cannot be resolved from Secret Manager or env."""


class SecretManagerClientProtocol(Protocol):
    """Minimal protocol matching google.cloud.secretmanager.SecretManagerServiceClient."""

    def access_secret_version(self, request: dict[str, str]) -> Any: ...


@dataclass(frozen=True)
class _CachedSecret:
    value: str
    expires_at: float


class SecretProvider:
    """Secure secret resolver backed by Google Cloud Secret Manager.

    Resolution order:
    1. In-memory TTL cache (prevents redundant RPCs and never logs values).
    2. Google Cloud Secret Manager (`projects/{project}/secrets/{id}/versions/{version}`).
    3. Controlled environment variable fallback ONLY when `allow_env_secret_fallback=True`
       (intended exclusively for local development and automated tests).
    """

    def __init__(
        self,
        settings: AppSettings | None = None,
        *,
        client: SecretManagerClientProtocol | None = None,
        cache_ttl_seconds: int = 300,
    ) -> None:
        self._settings = settings or get_settings()
        self._client = client
        self._cache_ttl_seconds = cache_ttl_seconds
        self._cache: dict[str, _CachedSecret] = {}

    def _get_gcp_client(self) -> SecretManagerClientProtocol | None:
        if self._client is not None:
            return self._client
        if not self._settings.google_cloud_project:
            return None
        try:
            from google.cloud import secretmanager  # type: ignore[import-untyped]
        except ImportError:
            return None
        self._client = secretmanager.SecretManagerServiceClient()
        return self._client

    def get_secret(
        self,
        secret_id: str,
        *,
        env_var_fallback: str | None = None,
        version: str = "latest",
        required: bool = True,
    ) -> str | None:
        """Retrieve a secret string securely without logging its contents.

        Args:
            secret_id: Secret name in Google Cloud Secret Manager.
            env_var_fallback: Optional env var name allowed only in dev/test mode.
            version: Secret version identifier (defaults to 'latest').
            required: When True, raises SecretNotFoundError if unavailable.

        Returns:
            The secret string, or None when optional and unavailable.
        """
        cache_key = f"{secret_id}:{version}"
        now = time.monotonic()
        cached = self._cache.get(cache_key)
        if cached is not None and cached.expires_at > now:
            return cached.value

        client = self._get_gcp_client()
        if client is not None and self._settings.google_cloud_project:
            resource_name = (
                f"projects/{self._settings.google_cloud_project}"
                f"/secrets/{secret_id}/versions/{version}"
            )
            try:
                response = client.access_secret_version(request={"name": resource_name})
                payload = response.payload.data.decode("utf-8").strip()
                self._cache[cache_key] = _CachedSecret(
                    value=payload, expires_at=now + self._cache_ttl_seconds
                )
                return payload
            except Exception as exc:
                if not self._settings.allow_env_secret_fallback:
                    raise SecretNotFoundError(
                        f"Failed to retrieve secret '{secret_id}' from Google Cloud Secret Manager "
                        f"in project '{self._settings.google_cloud_project}'."
                    ) from exc

        if self._settings.allow_env_secret_fallback and env_var_fallback:
            env_value = os.getenv(env_var_fallback)
            if env_value:
                cleaned = env_value.strip()
                self._cache[cache_key] = _CachedSecret(
                    value=cleaned, expires_at=now + self._cache_ttl_seconds
                )
                return cleaned

        if required:
            raise SecretNotFoundError(
                f"Secret '{secret_id}' is not configured. Provision it in Google Cloud Secret "
                f"Manager (see infra/terraform/secrets.tf) or set '{env_var_fallback}' in local dev."
            )
        return None

    def get_json_secret(
        self,
        secret_id: str,
        *,
        env_var_fallback: str | None = None,
        version: str = "latest",
        required: bool = True,
    ) -> dict[str, Any] | None:
        """Retrieve and parse a JSON-encoded secret (e.g., OAuth token bundle)."""
        raw = self.get_secret(
            secret_id,
            env_var_fallback=env_var_fallback,
            version=version,
            required=required,
        )
        if raw is None:
            return None
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise SecretNotFoundError(
                f"Secret '{secret_id}' does not contain valid JSON."
            ) from exc
        if not isinstance(parsed, dict):
            raise SecretNotFoundError(
                f"Secret '{secret_id}' must decode to a JSON object."
            )
        return parsed

    def clear_cache(self) -> None:
        """Flush cached secret values from memory."""
        self._cache.clear()


@lru_cache(maxsize=1)
def get_secret_provider() -> SecretProvider:
    """Return the singleton SecretProvider configured for the current process."""
    return SecretProvider()
