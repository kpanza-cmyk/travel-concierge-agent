"""Tests verifying Secret Manager injection, caching, and zero hardcoded secrets in repository."""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from travel_concierge.config.settings import AppSettings
from travel_concierge.security.secret_manager import SecretNotFoundError, SecretProvider


def test_secret_provider_reads_secret_manager_and_caches_results():
    call_count = 0

    class FakeSmClient:
        def access_secret_version(self, request):
            nonlocal call_count
            call_count += 1
            assert request["name"] == (
                "projects/demo-proj/secrets/google-calendar-oauth-credentials/versions/latest"
            )
            return SimpleNamespace(
                payload=SimpleNamespace(data=b'{"client_id": "synthetic-client"}')
            )

    provider = SecretProvider(
        AppSettings(google_cloud_project="demo-proj", allow_env_secret_fallback=False),
        client=FakeSmClient(),
    )
    first = provider.get_json_secret("google-calendar-oauth-credentials")
    second = provider.get_json_secret("google-calendar-oauth-credentials")
    assert first == {"client_id": "synthetic-client"}
    assert second == first
    assert call_count == 1  # Served from TTL cache on second call


def test_secret_provider_blocks_env_fallback_in_production(monkeypatch):
    monkeypatch.setenv("TEST_ONLY_SECRET", "local-dev-value")
    prod_provider = SecretProvider(
        AppSettings(google_cloud_project=None, allow_env_secret_fallback=False)
    )
    with pytest.raises(SecretNotFoundError):
        prod_provider.get_secret("missing-secret", env_var_fallback="TEST_ONLY_SECRET")

    dev_provider = SecretProvider(
        AppSettings(google_cloud_project=None, allow_env_secret_fallback=True)
    )
    assert dev_provider.get_secret("missing-secret", env_var_fallback="TEST_ONLY_SECRET") == (
        "local-dev-value"
    )


def test_repository_contains_no_hardcoded_api_keys_or_internal_urls():
    repo_root = Path(__file__).resolve().parent.parent
    forbidden_patterns = [
        ("Google API key", re.compile(r"AIza[0-9A-Za-z\-_]{35}")),
        ("OAuth token", re.compile(r"ya29\.[0-9A-Za-z\-_]{20,}")),
        ("Private key block", re.compile(r"-----BEGIN (?:RSA |EC )?PRIVATE KEY-----")),
        ("Corp internal URL", re.compile(r"\.corp\.google\.com")),
        ("Internal Google3 path", re.compile(r"/google/src/")),
    ]
    scan_dirs = [
        repo_root / "travel_concierge",
        repo_root / "infra",
        repo_root / "deployment",
        repo_root / "eval",
        repo_root / "docs",
    ]

    findings: list[str] = []
    for base in scan_dirs:
        if not base.exists():
            continue
        for file_path in base.rglob("*"):
            if not file_path.is_file() or "__pycache__" in file_path.parts:
                continue
            text = file_path.read_text(encoding="utf-8", errors="ignore")
            for label, pattern in forbidden_patterns:
                if pattern.search(text):
                    findings.append(f"{label} found in {file_path.relative_to(repo_root)}")

    assert findings == [], f"Security scan failed: {findings}"
