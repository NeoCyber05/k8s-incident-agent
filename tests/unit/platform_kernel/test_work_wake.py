import asyncio
import json
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from aiops_its.platform_kernel.work_wake import (
    WorkKind,
    PostgresWakeListener,
    publish_work_wakeup,
)


class RecordingSession:
    """Minimal AsyncSession stand-in that records pg_notify payloads."""

    def __init__(self, dialect_name: str = "postgresql") -> None:
        self.pg_notify_payloads: list[str] = []
        self._dialect_name = dialect_name
        self.execute_calls: list[tuple[object, object]] = []

    async def connection(self):
        return SimpleNamespace(dialect=SimpleNamespace(name=self._dialect_name))

    async def execute(self, statement, parameters=None):
        self.execute_calls.append((statement, parameters))
        params = parameters or {}
        payload = params.get("payload")
        if payload is not None:
            self.pg_notify_payloads.append(payload)
        return SimpleNamespace()


@pytest.mark.asyncio
async def test_publish_coalesces_duplicate_kinds_into_compact_sorted_payload():
    session = RecordingSession()

    await publish_work_wakeup(session, WorkKind.RCA, WorkKind.RCA)

    assert session.pg_notify_payloads == ['{"kinds":["rca"]}']


@pytest.mark.asyncio
async def test_publish_sorts_multiple_kinds_for_stable_payload():
    session = RecordingSession()

    await publish_work_wakeup(session, WorkKind.RCA, WorkKind.NOTIFICATION, WorkKind.RCA)

    assert session.pg_notify_payloads == ['{"kinds":["notification","rca"]}']
    assert json.loads(session.pg_notify_payloads[0])["kinds"] == ["notification", "rca"]


@pytest.mark.asyncio
async def test_publish_includes_chat_session_kind():
    session = RecordingSession()
    await publish_work_wakeup(session, WorkKind.CHAT_SESSION, WorkKind.NOTIFICATION)
    assert session.pg_notify_payloads == ['{"kinds":["chat_session","notification"]}']


@pytest.mark.asyncio
async def test_publish_uses_pg_notify_on_postgresql_only():
    session = RecordingSession(dialect_name="postgresql")

    await publish_work_wakeup(session, WorkKind.NOTIFICATION)

    assert len(session.execute_calls) == 1
    statement, parameters = session.execute_calls[0]
    assert isinstance(statement, type(text("SELECT 1")))
    sql = str(statement)
    assert "pg_notify" in sql
    assert parameters["channel"] == "aiops_work_available"
    assert parameters["payload"] == '{"kinds":["notification"]}'


@pytest.mark.asyncio
async def test_publish_is_noop_on_sqlite():
    session = RecordingSession(dialect_name="sqlite")

    await publish_work_wakeup(session, WorkKind.RCA, WorkKind.NOTIFICATION)

    assert session.pg_notify_payloads == []
    assert session.execute_calls == []


@pytest.mark.asyncio
async def test_publish_with_no_kinds_is_noop():
    session = RecordingSession()

    await publish_work_wakeup(session)

    assert session.pg_notify_payloads == []
    assert session.execute_calls == []


class _FakeConnection:
    def __init__(self, *, fail_add_listener: bool = False) -> None:
        self.fail_add_listener = fail_add_listener
        self.closed = False
        self.listeners: dict[str, list] = {}
        self.add_listener_calls = 0

    async def add_listener(self, channel: str, callback) -> None:
        self.add_listener_calls += 1
        if self.fail_add_listener:
            raise ConnectionError("listener connection lost")
        self.listeners.setdefault(channel, []).append(callback)

    async def remove_listener(self, channel: str, callback) -> None:
        callbacks = self.listeners.get(channel, [])
        if callback in callbacks:
            callbacks.remove(callback)

    async def close(self) -> None:
        self.closed = True

    def deliver(self, channel: str, payload: str) -> None:
        for callback in list(self.listeners.get(channel, [])):
            callback(self, 0, channel, payload)


@pytest.mark.asyncio
async def test_listener_wait_times_out_with_empty_set():
    connection = _FakeConnection()

    async def connect(_dsn: str):
        return connection

    listener = PostgresWakeListener(dsn="postgresql://example", connect=connect)
    try:
        kinds = await listener.wait(timeout_seconds=0.05)
        assert kinds == set()
    finally:
        await listener.close()


@pytest.mark.asyncio
async def test_listener_wait_returns_kinds_from_notification():
    connection = _FakeConnection()

    async def connect(_dsn: str):
        return connection

    listener = PostgresWakeListener(dsn="postgresql://example", connect=connect)

    async def deliver_soon():
        await asyncio.sleep(0.02)
        connection.deliver("aiops_work_available", '{"kinds":["rca"]}')

    deliver_task = asyncio.create_task(deliver_soon())
    try:
        kinds = await listener.wait(timeout_seconds=1.0)
        assert kinds == {WorkKind.RCA}
    finally:
        await deliver_task
        await listener.close()


@pytest.mark.asyncio
async def test_listener_reconnect_returns_both_work_kinds():
    attempts = {"count": 0}

    async def connect(_dsn: str):
        attempts["count"] += 1
        if attempts["count"] == 1:
            return _FakeConnection(fail_add_listener=True)
        return _FakeConnection()

    listener = PostgresWakeListener(
        dsn="postgresql://example",
        connect=connect,
        reconnect_initial_seconds=0.01,
        reconnect_max_seconds=0.05,
    )
    try:
        kinds = await listener.wait(timeout_seconds=1.0)
        assert kinds == set(WorkKind)
        assert attempts["count"] >= 2
    finally:
        await listener.close()


@pytest.mark.asyncio
async def test_listener_wait_propagates_cancellation():
    connection = _FakeConnection()

    async def connect(_dsn: str):
        return connection

    listener = PostgresWakeListener(dsn="postgresql://example", connect=connect)
    wait_task = asyncio.create_task(listener.wait(timeout_seconds=5.0))
    await asyncio.sleep(0.02)
    wait_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await wait_task
    await listener.close()


@pytest.mark.asyncio
async def test_listener_close_stops_wait_and_closes_connection():
    connection = _FakeConnection()

    async def connect(_dsn: str):
        return connection

    listener = PostgresWakeListener(dsn="postgresql://example", connect=connect)
    wait_task = asyncio.create_task(listener.wait(timeout_seconds=5.0))
    await asyncio.sleep(0.02)
    await listener.close()

    kinds = await wait_task
    assert kinds == set()
    assert connection.closed is True


@pytest.mark.asyncio
async def test_listener_coalesces_kinds_when_wake_queue_is_full():
    connection = _FakeConnection()

    async def connect(_dsn: str):
        return connection

    listener = PostgresWakeListener(dsn="postgresql://example", connect=connect)
    await listener._ensure_started()
    await asyncio.sleep(0.02)

    # Fill the bounded queue without a waiter consuming events.
    for _ in range(4):
        connection.deliver("aiops_work_available", '{"kinds":["rca"]}')
    assert listener._queue.full()

    connection.deliver("aiops_work_available", '{"kinds":["notification"]}')
    assert listener._queue.qsize() == 1
    coalesced = listener._queue.get_nowait()
    assert coalesced == {WorkKind.RCA, WorkKind.NOTIFICATION}

    await listener.close()


def test_work_wake_reconnect_bounds_require_initial_le_max():
    from pydantic import ValidationError

    from aiops_its.platform_kernel.config import Settings

    configured = Settings(
        _env_file=None,
        WORK_WAKE_RECONNECT_INITIAL_SECONDS=0.5,
        WORK_WAKE_RECONNECT_MAX_SECONDS=30.0,
    )
    assert configured.WORK_WAKE_RECONNECT_INITIAL_SECONDS <= configured.WORK_WAKE_RECONNECT_MAX_SECONDS

    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            WORK_WAKE_RECONNECT_INITIAL_SECONDS=10.0,
            WORK_WAKE_RECONNECT_MAX_SECONDS=1.0,
        )
