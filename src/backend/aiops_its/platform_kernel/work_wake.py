"""Transaction-scoped PostgreSQL wake hints for durable work queues.

LISTEN/NOTIFY is only a low-latency hint. Queue rows remain the source of truth.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from contextlib import suppress
from datetime import datetime
from enum import Enum
from typing import Any, Generic, Protocol, TypeVar, runtime_checkable

import asyncpg
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.observability import get_logger

logger = get_logger(__name__)

ConnectFn = Callable[[str], Awaitable[Any]]

# Wake hints only; keep a tiny buffer and coalesce under pressure.
_WAKE_QUEUE_MAXSIZE = 4


class WorkKind(str, Enum):
    RCA = "rca"
    NOTIFICATION = "notification"
    CHAT_SESSION = "chat_session"


def _encode_kinds_payload(*kinds: WorkKind) -> str | None:
    unique = sorted({kind.value for kind in kinds})
    if not unique:
        return None
    return json.dumps({"kinds": unique}, separators=(",", ":"))


def _parse_kinds_payload(payload: str | None) -> set[WorkKind]:
    if not payload:
        return set(WorkKind)
    try:
        data = json.loads(payload)
    except json.JSONDecodeError:
        logger.warning("work_wake_payload_invalid")
        return set(WorkKind)

    raw_kinds = data.get("kinds") if isinstance(data, dict) else None
    if not isinstance(raw_kinds, list):
        logger.warning("work_wake_payload_invalid")
        return set(WorkKind)

    parsed: set[WorkKind] = set()
    for item in raw_kinds:
        try:
            parsed.add(WorkKind(str(item)))
        except ValueError:
            continue
    return parsed or set(WorkKind)


def database_url_to_asyncpg_dsn(url: str) -> str:
    for prefix in ("postgresql+asyncpg://", "postgresql://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql://" + url[len(prefix) :]
    return url


async def publish_work_wakeup(
    session: AsyncSession,
    *kinds: WorkKind,
    channel: str | None = None,
) -> None:
    """Queue transaction-scoped pg_notify calls; PostgreSQL delivers on commit."""
    payload = _encode_kinds_payload(*kinds)
    if payload is None:
        return

    connection = await session.connection()
    if connection.dialect.name != "postgresql":
        return

    await session.execute(
        text("SELECT pg_notify(:channel, :payload)"),
        {
            "channel": channel or settings.WORK_WAKE_CHANNEL,
            "payload": payload,
        },
    )
    # Do not log payload contents or connection details.
    logger.info("work_wake_published")


class PostgresWakeListener:
    """Dedicated asyncpg LISTEN connection with reconnect-safe full rescan signal."""

    def __init__(
        self,
        dsn: str | None = None,
        *,
        channel: str | None = None,
        reconnect_initial_seconds: float | None = None,
        reconnect_max_seconds: float | None = None,
        connect: ConnectFn | None = None,
    ) -> None:
        self._dsn = dsn or database_url_to_asyncpg_dsn(settings.DATABASE_URL)
        self._channel = channel or settings.WORK_WAKE_CHANNEL
        self._reconnect_initial = (
            reconnect_initial_seconds
            if reconnect_initial_seconds is not None
            else settings.WORK_WAKE_RECONNECT_INITIAL_SECONDS
        )
        self._reconnect_max = (
            reconnect_max_seconds
            if reconnect_max_seconds is not None
            else settings.WORK_WAKE_RECONNECT_MAX_SECONDS
        )
        self._connect: ConnectFn = connect or asyncpg.connect
        self._queue: asyncio.Queue[set[WorkKind]] = asyncio.Queue(maxsize=_WAKE_QUEUE_MAXSIZE)
        self._closed = False
        self._closed_event = asyncio.Event()
        self._connection: Any | None = None
        self._listen_task: asyncio.Task[None] | None = None
        self._start_lock = asyncio.Lock()

    def _offer_kinds(self, kinds: set[WorkKind]) -> None:
        """Enqueue wake kinds; on pressure, coalesce into one hint."""
        try:
            self._queue.put_nowait(kinds)
            return
        except asyncio.QueueFull:
            pass

        merged = set(kinds)
        while True:
            try:
                merged |= self._queue.get_nowait()
            except asyncio.QueueEmpty:
                break
        try:
            self._queue.put_nowait(merged)
        except asyncio.QueueFull:
            # A concurrent waiter drained the slot; wake is only a hint.
            logger.warning("work_wake_queue_coalesce_dropped")

    async def wait(self, timeout_seconds: float) -> set[WorkKind]:
        await self._ensure_started()
        get_task = asyncio.create_task(self._queue.get())
        close_task = asyncio.create_task(self._closed_event.wait())
        try:
            done, pending = await asyncio.wait(
                {get_task, close_task},
                timeout=timeout_seconds,
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in pending:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
            if self._closed:
                return set()
            if get_task in done and not get_task.cancelled():
                return get_task.result()
            return set()
        except asyncio.CancelledError:
            get_task.cancel()
            close_task.cancel()
            with suppress(asyncio.CancelledError):
                await get_task
            with suppress(asyncio.CancelledError):
                await close_task
            raise

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._closed_event.set()
        listen_task = self._listen_task
        if listen_task is not None:
            listen_task.cancel()
            with suppress(asyncio.CancelledError):
                await listen_task
            self._listen_task = None
        await self._close_connection()

    async def _ensure_started(self) -> None:
        if self._closed:
            return
        async with self._start_lock:
            if self._closed:
                return
            if self._listen_task is None or self._listen_task.done():
                self._listen_task = asyncio.create_task(self._listen_loop())

    async def _listen_loop(self) -> None:
        delay = self._reconnect_initial
        reconnected = False
        while not self._closed:
            terminated = asyncio.Event()
            try:
                connection = await self._connect(self._dsn)
                self._connection = connection
                self._attach_termination_listener(connection, terminated)
                await connection.add_listener(self._channel, self._on_notify)
                logger.info("work_wake_listener_connected")
                if reconnected:
                    self._offer_kinds(set(WorkKind))
                delay = self._reconnect_initial
                reconnected = False
                await self._wait_until_terminated(connection, terminated)
                if self._closed:
                    break
                logger.warning("work_wake_listener_disconnected")
                reconnected = True
            except asyncio.CancelledError:
                raise
            except Exception:
                if self._closed:
                    break
                logger.warning("work_wake_listener_connect_failed")
                reconnected = True
            finally:
                await self._close_connection()

            if self._closed:
                break
            await asyncio.sleep(delay)
            delay = min(delay * 2, self._reconnect_max)

    def _on_notify(
        self,
        _connection: Any,
        _pid: int,
        _channel: str,
        payload: str,
    ) -> None:
        if self._closed:
            return
        self._offer_kinds(_parse_kinds_payload(payload))

    @staticmethod
    def _attach_termination_listener(connection: Any, terminated: asyncio.Event) -> None:
        callback = getattr(connection, "add_termination_listener", None)
        if callable(callback):
            callback(lambda _conn: terminated.set())

    async def _wait_until_terminated(self, connection: Any, terminated: asyncio.Event) -> None:
        if terminated.is_set():
            return
        if hasattr(connection, "is_closed") and callable(connection.is_closed):
            while not self._closed and not terminated.is_set():
                try:
                    closed = connection.is_closed()
                except Exception:
                    break
                if closed:
                    break
                try:
                    await asyncio.wait_for(terminated.wait(), timeout=0.5)
                except asyncio.TimeoutError:
                    continue
            return
        await terminated.wait()

    async def _close_connection(self) -> None:
        connection = self._connection
        self._connection = None
        if connection is None:
            return
        with suppress(Exception):
            remove_listener = getattr(connection, "remove_listener", None)
            if callable(remove_listener):
                await remove_listener(self._channel, self._on_notify)
        with suppress(Exception):
            close = getattr(connection, "close", None)
            if callable(close):
                result = close()
                if asyncio.iscoroutine(result):
                    await result


WorkItemT = TypeVar("WorkItemT")


@runtime_checkable
class DurableWorkRepository(Protocol, Generic[WorkItemT]):
    async def claim_due(
        self,
        worker_id: str,
        now: datetime,
        lease_seconds: int,
        limit: int,
    ) -> list[WorkItemT]: ...

    async def next_due_at(self) -> datetime | None: ...

    async def renew_lease(
        self,
        work_id: str,
        claim_token: str,
        now: datetime,
        lease_seconds: int,
    ) -> bool: ...

    async def recover_expired_leases(self, now: datetime) -> int: ...
