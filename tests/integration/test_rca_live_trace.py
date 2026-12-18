import pytest

from k8s_incident_agent.rca.live_trace import LiveTraceWriter, RcaTraceRepository
from k8s_incident_agent.rca.trace import TraceEventDraft, TraceEventKind, TraceEventStatus, TraceRecorder


@pytest.fixture
def factory(mongo_session_factory):
    return mongo_session_factory


def draft(phase: str) -> TraceEventDraft:
    return TraceEventDraft(phase=phase, kind=TraceEventKind.PHASE, status=TraceEventStatus.RUNNING)


@pytest.mark.asyncio
async def test_each_recorded_step_is_persisted_and_published_immediately(factory, mongo_db):
    writer = LiveTraceWriter(factory, run_id="run-1", alert_id="alert-1")
    await writer.reset()
    recorder = TraceRecorder(on_record=writer.enqueue)

    recorder.record(draft("collect_context"))
    recorder.record(draft("rank_root_causes"))
    await writer.drain()

    async with factory() as session:
        stored = await RcaTraceRepository(session).list_for_run("run-1")
    assert [event["phase"] for event in stored] == ["collect_context", "rank_root_causes"]
    # On MongoDB live UI events go through the outbox that the change-stream relay tails.
    outbox = await mongo_db.outbox_events.find({"topic": "live.rca.trace"}).sort("created_at", 1).to_list(None)
    assert [doc["payload"]["sequence"] for doc in outbox] == [1, 2]
    assert {doc["payload"]["run_id"] for doc in outbox} == {"run-1"}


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


@pytest.mark.asyncio
async def test_trace_endpoint_returns_live_steps_in_order(mongo_db):
    import httpx
    from k8s_incident_agent.apps.api import create_app

    writer = LiveTraceWriter(mongo_db, run_id="run-9", alert_id="alert-9")
    recorder = TraceRecorder(on_record=writer.enqueue)
    recorder.record(draft("collect_context"))
    recorder.record(draft("analyze"))
    await writer.drain()

    app = create_app(db=mongo_db)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/api/v1/rca-runs/run-9/trace")

    assert response.status_code == 200
    assert [item["phase"] for item in response.json()["items"]] == ["collect_context", "analyze"]
