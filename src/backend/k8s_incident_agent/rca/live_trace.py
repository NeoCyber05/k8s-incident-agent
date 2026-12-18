"""Live, append-only persistence of RCA trace steps for real-time UI on MongoDB."""

from __future__ import annotations

import asyncio
import concurrent.futures
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, AsyncIterator, Callable, Optional, Union
import uuid

from pymongo.asynchronous.database import AsyncDatabase
from k8s_incident_agent.platform_kernel.live_events import publish_live_event
from k8s_incident_agent.platform_kernel.observability import get_logger
from k8s_incident_agent.rca.documents import trace_event_to_document
from k8s_incident_agent.rca.schema import RCA_TRACE_EVENTS_COLLECTION
from k8s_incident_agent.rca.trace import TraceEvent, trace_event_to_dict

logger = get_logger("k8s_incident_agent.rca.live_trace")


@dataclass
class RcaTraceEventModel:
    id: str = ""
    run_id: str = ""
    sequence: int = 0
    payload: dict[str, Any] = field(default_factory=dict)
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


class RcaTraceRepository:
    def __init__(self, session_or_db: Any) -> None:
        self.db = session_or_db
        self.session = None
        self._traces_col = self.db[RCA_TRACE_EVENTS_COLLECTION]

    async def list_for_run(self, run_id: str) -> list[dict[str, Any]]:
        cursor = self._traces_col.find({"run_id": run_id}).sort("sequence", 1)
        return [doc["payload"] async for doc in cursor]


class LiveTraceWriter:
    """Persists and publishes each trace step without blocking or failing the RCA run."""

    def __init__(
        self,
        session_factory: Callable[[], Any],
        *,
        run_id: str,
        alert_id: str,
        db_lock: "asyncio.Lock | None" = None,
    ) -> None:
        self._session_factory = session_factory
        self._run_id = run_id
        self._alert_id = alert_id
        self._queue: asyncio.Queue[TraceEvent] = asyncio.Queue()
        self._worker: "asyncio.Task[None] | concurrent.futures.Future[None] | None" = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._db_lock = db_lock or asyncio.Lock()

    @asynccontextmanager
    async def _db(self) -> AsyncIterator[Any]:
        """Yield a database handle from a db, a sync/async factory, or a context-manager factory."""
        source = self._session_factory
        if isinstance(source, AsyncDatabase) or hasattr(source, "__getitem__"):
            yield source
            return
        target = source()
        if hasattr(target, "__aenter__"):
            async with target as db:
                yield db
        elif hasattr(target, "__await__"):
            yield await target
        else:
            yield target

    async def reset(self) -> None:
        """Drop steps from a previous attempt of the same run."""
        self._loop = asyncio.get_running_loop()
        try:
            async with self._db() as db:
                await db[RCA_TRACE_EVENTS_COLLECTION].delete_many({"run_id": self._run_id})
        except Exception as exc:
            logger.warning(f"rca_live_trace_reset_failed: {exc}")

    def enqueue(self, event: TraceEvent) -> None:
        self._queue.put_nowait(event)
        if self._worker is not None and not self._worker.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = self._loop
        if loop is None:
            logger.warning("rca_live_trace_enqueue_failed: no event loop available")
            return
        self._loop = loop
        self._worker = asyncio.run_coroutine_threadsafe(self._run(), loop)

    async def drain(self) -> None:
        if self._worker is None:
            return
        if isinstance(self._worker, concurrent.futures.Future):
            await asyncio.wrap_future(self._worker)
        else:
            await self._worker

    async def _run(self) -> None:
        while not self._queue.empty():
            event = self._queue.get_nowait()
            try:
                await self._write(event)
            except Exception as exc:
                logger.warning(f"rca_live_trace_write_failed: {exc}")

    async def _write(self, event: TraceEvent) -> None:
        payload = trace_event_to_dict(event)
        async with self._db_lock, self._db() as db:
            doc = trace_event_to_document(self._run_id, event.sequence, payload)
            await db[RCA_TRACE_EVENTS_COLLECTION].insert_one(doc)
            await publish_live_event(
                db,
                None,
                "rca.trace",
                {"run_id": self._run_id, "alert_id": self._alert_id, "sequence": event.sequence, "event": payload},
            )
