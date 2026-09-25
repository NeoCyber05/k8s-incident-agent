import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.platform_kernel import live_events
from aiops_its.platform_kernel.database import Base
from aiops_its.rca.live_trace import LiveTraceWriter, RcaTraceRepository
from aiops_its.rca.trace import TraceEventDraft, TraceEventKind, TraceEventStatus, TraceRecorder


@pytest.fixture
async def factory():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


def draft(phase: str) -> TraceEventDraft:
    return TraceEventDraft(phase=phase, kind=TraceEventKind.PHASE, status=TraceEventStatus.RUNNING)


@pytest.mark.asyncio
async def test_each_recorded_step_is_persisted_and_published_immediately(factory):
    published = []
    live_events.set_local_dispatch(lambda event, payload: published.append((event, payload["sequence"])))
    writer = LiveTraceWriter(factory, run_id="run-1", alert_id="alert-1")
    await writer.reset()
    recorder = TraceRecorder(on_record=writer.enqueue)

    recorder.record(draft("collect_context"))
    recorder.record(draft("rank_root_causes"))
    await writer.drain()

    async with factory() as session:
        stored = await RcaTraceRepository(session).list_for_run("run-1")
    assert [event["phase"] for event in stored] == ["collect_context", "rank_root_causes"]
    assert published == [("rca.trace", 1), ("rca.trace", 2)]
    live_events.set_local_dispatch(None)


@pytest.mark.asyncio
async def test_retry_attempt_replaces_previous_live_trace(factory):
    first = LiveTraceWriter(factory, run_id="run-1", alert_id="alert-1")
    await first.reset()
    TraceRecorder(on_record=first.enqueue).record(draft("old_attempt"))
    await first.drain()

    second = LiveTraceWriter(factory, run_id="run-1", alert_id="alert-1")
    await second.reset()
    TraceRecorder(on_record=second.enqueue).record(draft("new_attempt"))
    await second.drain()

    async with factory() as session:
        stored = await RcaTraceRepository(session).list_for_run("run-1")
    assert [event["phase"] for event in stored] == ["new_attempt"]


@pytest.mark.asyncio
async def test_writer_failure_never_breaks_the_rca_run(factory):
    writer = LiveTraceWriter(factory, run_id="run-1", alert_id="alert-1")
    TraceRecorder(on_record=writer.enqueue).record(draft("x"))  # reset() skipped: table row still inserts
    await writer.drain()

    broken = LiveTraceWriter(lambda: (_ for _ in ()).throw(RuntimeError("db down")), run_id="r", alert_id="a")
    TraceRecorder(on_record=broken.enqueue).record(draft("y"))
    await broken.drain()  # must not raise


def test_trace_endpoint_returns_live_steps_in_order(tmp_path):
    import asyncio
    from fastapi.testclient import TestClient
    from aiops_its.apps.api import create_app

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def seed():
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        writer = LiveTraceWriter(factory, run_id="run-9", alert_id="alert-9")
        recorder = TraceRecorder(on_record=writer.enqueue)
        recorder.record(draft("collect_context"))
        recorder.record(draft("analyze"))
        await writer.drain()

    asyncio.run(seed())
    with TestClient(create_app(session_factory=factory)) as client:
        response = client.get("/api/v1/rca-runs/run-9/trace")

    assert response.status_code == 200
    assert [item["phase"] for item in response.json()["items"]] == ["collect_context", "analyze"]
