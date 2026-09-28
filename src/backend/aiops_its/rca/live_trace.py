"""Live, append-only persistence of RCA trace steps for real-time UI."""

from __future__ import annotations

import asyncio
import concurrent.futures
from datetime import datetime, timezone
from typing import Any, Callable
import uuid

from sqlalchemy import JSON, DateTime, Index, Integer, String, UniqueConstraint, delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from aiops_its.platform_kernel.database import Base
from aiops_its.platform_kernel.live_events import publish_live_event
from aiops_its.platform_kernel.observability import get_logger
from aiops_its.rca.trace import TraceEvent, trace_event_to_dict

logger = get_logger("aiops_its.rca.live_trace")


class RcaTraceEventModel(Base):
    __tablename__ = "rca_trace_event"
    __table_args__ = (
        UniqueConstraint("run_id", "sequence", name="uq_rca_trace_event_run_sequence"),
        Index("ix_rca_trace_event_run", "run_id", "sequence"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(64), nullable=False)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class RcaTraceRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_for_run(self, run_id: str) -> list[dict[str, Any]]:
        rows = (
            await self.session.execute(
                select(RcaTraceEventModel.payload)
                .where(RcaTraceEventModel.run_id == run_id)
                .order_by(RcaTraceEventModel.sequence)
            )
        ).scalars()
        return list(rows)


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
        # Some backends used in tests (e.g. a single shared SQLite connection)
        # cannot tolerate a second session committing while the caller's own
        # session is mid-transaction. When a lock is supplied, share it with
        # the caller so live writes and the caller's own commits never
        # interleave on the same connection.
        self._db_lock = db_lock or asyncio.Lock()

    async def reset(self) -> None:
        """Drop steps from a previous attempt of the same run."""
        # Captured while we know a loop is actually running: callers that
        # later invoke enqueue() from a node scheduler with no *current*
        # running-loop context (e.g. LangGraph's own coroutine trampoline)
        # can still schedule work onto this loop thread-safely.
        self._loop = asyncio.get_running_loop()
        try:
            async with self._session_factory() as session:
                await session.execute(delete(RcaTraceEventModel).where(RcaTraceEventModel.run_id == self._run_id))
                await session.commit()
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
        # A single consumer keeps rows and notifications in sequence order.
        while not self._queue.empty():
            event = self._queue.get_nowait()
            try:
                await self._write(event)
            except Exception as exc:
                logger.warning(f"rca_live_trace_write_failed: {exc}")

    async def _write(self, event: TraceEvent) -> None:
        payload = trace_event_to_dict(event)
        async with self._db_lock:
            async with self._session_factory() as session:
                session.add(
                    RcaTraceEventModel(
                        id=str(uuid.uuid4()),
                        run_id=self._run_id,
                        sequence=event.sequence,
                        payload=payload,
                        created_at=datetime.now(timezone.utc),
                    )
                )
                await publish_live_event(
                    session,
                    "rca.trace",
                    {"run_id": self._run_id, "alert_id": self._alert_id, "sequence": event.sequence, "event": payload},
                )
                await session.commit()
