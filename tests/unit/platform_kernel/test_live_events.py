import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.platform_kernel import live_events
from aiops_its.platform_kernel.live_events import MAX_NOTIFY_BYTES, publish_live_event


@pytest.fixture
async def factory():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


@pytest.fixture(autouse=True)
def reset_dispatch():
    yield
    live_events.set_local_dispatch(None)


@pytest.mark.asyncio
async def test_event_is_dispatched_only_after_commit(factory):
    received = []
    live_events.set_local_dispatch(lambda event, payload: received.append((event, payload)))

    async with factory() as session:
        await publish_live_event(session, "incident.updated", {"incident_id": "i-1"})
        assert received == []
        await session.commit()

    assert received == [("incident.updated", {"incident_id": "i-1"})]


@pytest.mark.asyncio
async def test_rolled_back_event_is_dropped(factory):
    received = []
    live_events.set_local_dispatch(lambda event, payload: received.append(event))

    async with factory() as session:
        await publish_live_event(session, "incident.updated", {"incident_id": "i-1"})
        await session.rollback()

    assert received == []


def test_oversized_payload_is_reduced_to_reference_keys():
    big = {"run_id": "r-1", "alert_id": "a-1", "sequence": 3, "event": {"observation_summary": "x" * MAX_NOTIFY_BYTES}}

    envelope = live_events.encode_envelope("rca.trace", big)

    assert len(envelope.encode("utf-8")) <= MAX_NOTIFY_BYTES
    decoded = live_events.decode_envelope(envelope)
    assert decoded == ("rca.trace", {"run_id": "r-1", "alert_id": "a-1", "sequence": 3, "truncated": True})
