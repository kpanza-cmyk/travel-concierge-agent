"""ADK Plugin scheduling non-blocking asynchronous memory consolidation after turns."""

from __future__ import annotations

from typing import Any

from travel_concierge.memory.async_memory import (
    AsyncMemoryConsolidationWorker,
    MemoryConsolidationJob,
    get_async_memory_worker,
)
from travel_concierge.observability.logging import get_logger

try:
    from google.adk.plugins.base_plugin import BasePlugin
except ImportError:  # pragma: no cover

    class BasePlugin:  # type: ignore[no-redef]
        def __init__(self, name: str) -> None:
            self.name = name


logger = get_logger(__name__)


class AsyncMemoryConsolidationPlugin(BasePlugin):
    """Triggers background memory extraction & Vertex Memory Bank sync without UI blocking."""

    def __init__(
        self,
        *,
        worker: AsyncMemoryConsolidationWorker | None = None,
        name: str = "async_memory_consolidation_plugin",
    ) -> None:
        super().__init__(name=name)
        self._worker = worker
        self._turn_buffers: dict[str, list[str]] = {}

    @property
    def worker(self) -> AsyncMemoryConsolidationWorker:
        return self._worker if self._worker is not None else get_async_memory_worker()

    async def on_user_message_callback(
        self, *, invocation_context: Any, user_message: Any
    ) -> Any:
        inv_id = getattr(invocation_context, "invocation_id", str(id(invocation_context)))
        parts = getattr(user_message, "parts", None) or []
        texts = [getattr(p, "text", "") for p in parts if getattr(p, "text", None)]
        if texts:
            self._turn_buffers.setdefault(inv_id, []).append("\n".join(texts))
        return None

    async def after_run_callback(self, *, invocation_context: Any) -> None:
        inv_id = getattr(invocation_context, "invocation_id", str(id(invocation_context)))
        buffered = self._turn_buffers.pop(inv_id, [])
        if not buffered:
            return

        session = getattr(invocation_context, "session", None)
        user_id = getattr(session, "user_id", "family_default")
        session_id = getattr(session, "id", inv_id)
        memory_service = getattr(invocation_context, "memory_service", None)
        root_agent = getattr(invocation_context, "agent", None)
        agent_name = getattr(root_agent, "name", "family_travel_concierge")

        job = MemoryConsolidationJob(
            user_id=user_id,
            session_id=session_id,
            turn_text="\n".join(buffered),
            agent_name=agent_name,
            adk_session=session,
            adk_memory_service=memory_service,
        )
        # Fire-and-forget onto event loop so user-facing response returns immediately.
        self.worker.enqueue_non_blocking(job)

    async def close(self) -> None:
        await self.worker.flush()
        logger.info("async_memory_plugin_flushed_on_close")
