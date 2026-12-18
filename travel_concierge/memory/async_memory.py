"""Asynchronous background memory extraction and consolidation worker.

Prevents expensive memory generation, PII scrubbing, deduplication, and Vertex AI
Memory Bank persistence from blocking the user-facing response loop.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from travel_concierge.memory.vector_memory_store import PersistentFamilyStore, get_family_store
from travel_concierge.observability.logging import get_logger
from travel_concierge.observability.pii_redaction import PiiRedactor, get_pii_redactor
from travel_concierge.observability.tracing import start_span

logger = get_logger(__name__)

# Patterns extracting durable family travel facts in both English and Portuguese.
_FACT_EXTRACTORS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "family_composition",
        re.compile(
            r"(?i)\b(?:\d+\s*(?:kids?|children|crian[çc]as?|filh[oa]s?|adults?|adultos?)"
            r"|ages?\s*\d+(?:\s*(?:and|e|,)\s*\d+)*|idades?\s*\d+(?:\s*e\s*\d+)*)\b[^.!\n]*"
        ),
    ),
    (
        "dietary_preference",
        re.compile(
            r"(?i)\b(?:vegetarian[oa]?|vegan[oa]?|gluten[- ]?free|sem gl[uú]ten|"
            r"lactose|alergia|allergy|allergic|kosher|halal)\b[^.!\n]*"
        ),
    ),
    (
        "budget_preference",
        re.compile(
            r"(?i)\b(?:budget|or[çc]amento|max(?:imum)?|at[eé])\s*(?:of|de)?\s*"
            r"(?:US\$|USD|R\$|BRL|\$|€|EUR)?\s*[\d,.]+[^.!\n]*"
        ),
    ),
    (
        "travel_style",
        re.compile(
            r"(?i)\b(?:beach|praia|resort|direct flights?|voos? diretos?|"
            r"no red[- ]?eye|sem escala|kid[- ]?friendly|crian[çc]a|stroller|carrinho|"
            r"wheelchair|acess[ií]vel|theme park|parque)\b[^.!\n]*"
        ),
    ),
)


@dataclass(frozen=True)
class MemoryConsolidationJob:
    """Queued asynchronous consolidation payload produced after a conversation turn."""

    user_id: str
    session_id: str
    turn_text: str
    agent_name: str
    enqueued_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    adk_session: Any | None = None
    adk_memory_service: Any | None = None


class AsyncMemoryConsolidationWorker:
    """Non-blocking background worker for PII-redacted memory consolidation.

    Uses `asyncio.create_task` with strong task references (preventing GC cancellation)
    and an `asyncio.Queue` so UI/agent turns return immediately while memory extraction
    and Vertex AI Memory Bank ingestion finish asynchronously.
    """

    def __init__(
        self,
        store: PersistentFamilyStore | None = None,
        redactor: PiiRedactor | None = None,
    ) -> None:
        self._store = store
        self._redactor = redactor or get_pii_redactor()
        self._background_tasks: set[asyncio.Task[Any]] = set()
        self._processed_jobs: int = 0
        self._extracted_memories: int = 0

    @property
    def store(self) -> PersistentFamilyStore:
        return self._store if self._store is not None else get_family_store()

    @property
    def stats(self) -> dict[str, int]:
        return {
            "in_flight_tasks": len(self._background_tasks),
            "processed_jobs": self._processed_jobs,
            "extracted_memories": self._extracted_memories,
        }

    def enqueue_non_blocking(self, job: MemoryConsolidationJob) -> asyncio.Task[int]:
        """Schedule memory consolidation in the background without blocking the caller."""
        task = asyncio.create_task(self._process_job(job), name=f"mem_consolidate_{job.session_id}")
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)
        logger.info(
            "async_memory_job_enqueued",
            user_id=job.user_id,
            session_id=job.session_id,
            agent_name=job.agent_name,
            in_flight_tasks=len(self._background_tasks),
        )
        return task

    async def _process_job(self, job: MemoryConsolidationJob) -> int:
        with start_span(
            "memory.consolidate_async",
            attributes={
                "concierge.user_id": job.user_id,
                "concierge.session_id": job.session_id,
                "gen_ai.agent.name": job.agent_name,
            },
        ) as span:
            # Always scrub PII BEFORE extracting or persisting memories.
            redaction = self._redactor.redact_text_with_report(job.turn_text)
            clean_text = redaction.redacted_text

            extracted_count = 0
            for category, pattern in _FACT_EXTRACTORS:
                for match in pattern.finditer(clean_text):
                    fact = match.group(0).strip(" ,.;:-")
                    if len(fact) < 6:
                        continue
                    await asyncio.to_thread(
                        self.store.upsert_semantic_memory,
                        user_id=job.user_id,
                        category=category,
                        fact_text=fact,
                    )
                    extracted_count += 1

            # Optionally sync session to ADK MemoryService (e.g. VertexAiMemoryBankService).
            if job.adk_memory_service is not None and job.adk_session is not None:
                try:
                    await job.adk_memory_service.add_session_to_memory(job.adk_session)
                except Exception as exc:
                    logger.warning(
                        "adk_memory_service_sync_failed",
                        session_id=job.session_id,
                        error=str(exc),
                    )

            self._processed_jobs += 1
            self._extracted_memories += extracted_count

            if span is not None:
                span.set_attribute("memory.extracted_count", extracted_count)
                span.set_attribute("memory.pii_redacted", redaction.had_pii)

            logger.info(
                "async_memory_job_completed",
                user_id=job.user_id,
                session_id=job.session_id,
                extracted_count=extracted_count,
                pii_redacted=redaction.had_pii,
            )
            return extracted_count

    async def flush(self) -> None:
        """Await all currently scheduled background memory tasks (useful for shutdown/tests)."""
        if not self._background_tasks:
            return
        await asyncio.gather(*list(self._background_tasks), return_exceptions=True)


_DEFAULT_WORKER: AsyncMemoryConsolidationWorker | None = None


def get_async_memory_worker() -> AsyncMemoryConsolidationWorker:
    """Return the singleton background memory consolidation worker."""
    global _DEFAULT_WORKER
    if _DEFAULT_WORKER is None:
        _DEFAULT_WORKER = AsyncMemoryConsolidationWorker()
    return _DEFAULT_WORKER
