"""Tests verifying Category 2 (Context & Memory): persistence, compaction, and async memory."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from travel_concierge.memory.async_memory import (
    AsyncMemoryConsolidationWorker,
    MemoryConsolidationJob,
)
from travel_concierge.memory.compaction import TokenSlidingWindowCompactor
from travel_concierge.memory.vector_memory_store import PersistentFamilyStore
from travel_concierge.plugins.async_memory_plugin import AsyncMemoryConsolidationPlugin


def test_persistent_sqlite_vector_memory_survives_reopen(tmp_path: Path):
    db_path = tmp_path / "persisted_family.db"

    store_1 = PersistentFamilyStore(db_path)
    store_1.upsert_family_profile(
        "family_persist",
        {"adults": 2, "children_ages": [5, 9], "home_airport_iata": "GRU"},
    )
    store_1.upsert_semantic_memory(
        user_id="family_persist",
        category="dietary_preference",
        fact_text="Youngest child has peanut allergy and family prefers vegetarian meals.",
    )
    store_1.upsert_semantic_memory(
        user_id="family_persist",
        category="travel_style",
        fact_text="Family loves beachfront resorts with kids pool and avoids red-eye flights.",
    )
    store_1.close()

    # Re-open from disk to prove cross-restart persistence
    store_2 = PersistentFamilyStore(db_path)
    try:
        profile = store_2.get_family_profile("family_persist")
        assert profile is not None
        assert profile["children_ages"] == [5, 9]

        results = store_2.search_semantic_memories(
            user_id="family_persist", query="vegetarian peanut allergy dining", top_k=2
        )
        assert len(results) >= 1
        assert "peanut allergy" in results[0].fact_text.lower()
    finally:
        store_2.close()


def test_token_sliding_window_compactor_reduces_context_and_redacts_pii():
    compactor = TokenSlidingWindowCompactor(max_token_budget=180, keep_recent_turns=2)
    messages = [
        {
            "role": "user",
            "content": (
                f"Turn {idx}: Planning a big family holiday with kids, contact "
                f"parent{idx}@example.com and lots of detailed beach hotel notes "
                + ("family resort details " * 8)
            ),
        }
        for idx in range(8)
    ]

    result = compactor.compact(messages)
    assert result.was_compacted is True
    assert result.dropped_turn_count >= 5
    assert result.estimated_tokens_after < result.estimated_tokens_before
    assert result.summary_text is not None
    assert "@example.com" not in result.summary_text
    assert "[REDACTED_EMAIL]" in result.summary_text


@pytest.mark.asyncio
async def test_async_memory_worker_runs_non_blocking_and_scrubs_pii(isolated_family_store):
    worker = AsyncMemoryConsolidationWorker(store=isolated_family_store)
    plugin = AsyncMemoryConsolidationPlugin(worker=worker)

    inv_ctx = SimpleNamespace(
        invocation_id="inv-async-1",
        session=SimpleNamespace(id="sess-1", user_id="family_async"),
        memory_service=None,
        agent=SimpleNamespace(name="family_travel_concierge"),
    )
    user_msg = SimpleNamespace(
        parts=[
            SimpleNamespace(
                text=(
                    "We have 2 kids ages 5 and 9, we are vegetarian, prefer direct flights, "
                    "budget of USD 4000. My email is family@example.com and CPF 123.456.789-00."
                )
            )
        ]
    )

    await plugin.on_user_message_callback(invocation_context=inv_ctx, user_message=user_msg)
    await plugin.after_run_callback(invocation_context=inv_ctx)

    # Flush background tasks deterministically in test
    await worker.flush()

    assert worker.stats["processed_jobs"] == 1
    assert worker.stats["extracted_memories"] >= 2

    stored = isolated_family_store.list_semantic_memories("family_async")
    assert len(stored) >= 2
    combined = " ".join(rec.fact_text for rec in stored)
    assert "family@example.com" not in combined
    assert "123.456.789-00" not in combined


@pytest.mark.asyncio
async def test_async_memory_worker_syncs_adk_memory_service(isolated_family_store):
    synced_sessions: list[str] = []

    class FakeMemoryBank:
        async def add_session_to_memory(self, session):
            await asyncio.sleep(0.01)
            synced_sessions.append(session.id)

    worker = AsyncMemoryConsolidationWorker(store=isolated_family_store)
    task = worker.enqueue_non_blocking(
        MemoryConsolidationJob(
            user_id="family_bank",
            session_id="sess-bank-99",
            turn_text="We prefer beach resorts with a budget of USD 3500.",
            agent_name="family_travel_concierge",
            adk_session=SimpleNamespace(id="sess-bank-99"),
            adk_memory_service=FakeMemoryBank(),
        )
    )
    assert not task.done()  # Returned immediately without blocking caller
    await worker.flush()
    assert synced_sessions == ["sess-bank-99"]
