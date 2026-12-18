"""History compaction and Google Cloud context caching configuration.

Prevents context window bloat on long family vacation planning threads through:
1. Native ADK `EventsCompactionConfig` (sliding-window + token-threshold compaction)
2. Native ADK `ContextCacheConfig` (Vertex AI / Gemini prefix context caching)
3. Deterministic `TokenSlidingWindowCompactor` utility for bounded history summarization
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from travel_concierge.config.settings import AppSettings, get_settings
from travel_concierge.observability.pii_redaction import PiiRedactor, get_pii_redactor


def build_events_compaction_config(settings: AppSettings | None = None) -> Any:
    """Build an ADK EventsCompactionConfig combining sliding-window and token-threshold triggers."""
    from google.adk.apps.app import EventsCompactionConfig

    active = settings or get_settings()
    return EventsCompactionConfig(
        compaction_interval=active.compaction_interval,
        overlap_size=active.compaction_overlap_size,
        token_threshold=active.compaction_token_threshold,
        event_retention_size=active.compaction_event_retention_size,
    )


def build_context_cache_config(settings: AppSettings | None = None) -> Any:
    """Build an ADK ContextCacheConfig for Vertex AI / Gemini prompt caching."""
    active = settings or get_settings()
    if not active.enable_context_caching:
        return None
    from google.adk.agents.context_cache_config import ContextCacheConfig

    return ContextCacheConfig(
        min_tokens=active.context_cache_min_tokens,
        ttl_seconds=active.context_cache_ttl_seconds,
        cache_intervals=10,
    )


@dataclass(frozen=True)
class CompactionResult:
    """Outcome of a deterministic sliding-window history compaction pass."""

    compacted_messages: list[dict[str, str]]
    summary_text: str | None
    dropped_turn_count: int
    estimated_tokens_before: int
    estimated_tokens_after: int
    was_compacted: bool


class TokenSlidingWindowCompactor:
    """Token-aware sliding-window compactor that summarizes older turns while keeping recent ones."""

    def __init__(
        self,
        *,
        max_token_budget: int = 4096,
        keep_recent_turns: int = 4,
        redactor: PiiRedactor | None = None,
    ) -> None:
        if max_token_budget < 128:
            raise ValueError("max_token_budget must be at least 128 tokens.")
        if keep_recent_turns < 1:
            raise ValueError("keep_recent_turns must be at least 1.")
        self.max_token_budget = max_token_budget
        self.keep_recent_turns = keep_recent_turns
        self._redactor = redactor or get_pii_redactor()

    @staticmethod
    def estimate_tokens(text: str) -> int:
        """Fast heuristic token estimator (~4 chars per token for Latin scripts)."""
        if not text:
            return 0
        return max(1, (len(text) + 3) // 4)

    def estimate_history_tokens(self, messages: list[dict[str, str]]) -> int:
        return sum(self.estimate_tokens(m.get("content", "")) + 4 for m in messages)

    def _summarize_dropped_turns(self, dropped: list[dict[str, str]]) -> str:
        highlights: list[str] = []
        for msg in dropped:
            role = msg.get("role", "user")
            content = self._redactor.redact_text(msg.get("content", "")).strip()
            snippet = content[:160] + ("..." if len(content) > 160 else "")
            if snippet:
                highlights.append(f"- {role}: {snippet}")
        joined = "\n".join(highlights[:12])
        return (
            f"[Compacted summary of {len(dropped)} earlier conversation turns]\n"
            f"{joined}"
        )

    def compact(self, messages: list[dict[str, str]]) -> CompactionResult:
        """Compact conversation history if total estimated tokens exceed `max_token_budget`."""
        before = self.estimate_history_tokens(messages)
        if before <= self.max_token_budget or len(messages) <= self.keep_recent_turns:
            return CompactionResult(
                compacted_messages=list(messages),
                summary_text=None,
                dropped_turn_count=0,
                estimated_tokens_before=before,
                estimated_tokens_after=before,
                was_compacted=False,
            )

        split_idx = max(1, len(messages) - self.keep_recent_turns)
        older = messages[:split_idx]
        recent = list(messages[split_idx:])
        summary = self._summarize_dropped_turns(older)

        compacted: list[dict[str, str]] = [
            {"role": "system", "content": summary},
            *recent,
        ]

        # If still over budget, progressively drop oldest retained turns until budget fits.
        while (
            len(compacted) > 2
            and self.estimate_history_tokens(compacted) > self.max_token_budget
        ):
            extra_dropped = compacted.pop(1)
            older.append(extra_dropped)
            summary = self._summarize_dropped_turns(older)
            compacted[0] = {"role": "system", "content": summary}

        after = self.estimate_history_tokens(compacted)
        return CompactionResult(
            compacted_messages=compacted,
            summary_text=summary,
            dropped_turn_count=len(older),
            estimated_tokens_before=before,
            estimated_tokens_after=after,
            was_compacted=True,
        )
