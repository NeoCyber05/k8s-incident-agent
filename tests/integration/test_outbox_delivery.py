from datetime import datetime, timezone
import pytest
pytest.importorskip("sqlalchemy")
from tests.mongo_seed import seed, flush
from k8s_incident_agent.platform_kernel.mongo import commit_unit
from sqlalchemy import select

from k8s_incident_agent.apps.outbox_relay import OutboxRelayWorker
from k8s_incident_agent.platform_kernel.database import OutboxEventModel
from k8s_incident_agent.platform_kernel.events import EventEnvelope
from k8s_incident_agent.platform_kernel.messaging import OutboxRepository


class FakePublisher:
    def __init__(self):
        self.published_events = []

    async def publish(self, topic: str, partition_key: str, payload: str) -> None:
        self.published_events.append({
            "topic": topic,
            "partition_key": partition_key,
            "payload": payload,
        })


@pytest.fixture
async def test_session_factory(mongo_session_factory):
    factory = mongo_session_factory
    yield factory



@pytest.mark.asyncio
async def test_outbox_relay_publishes_and_marks_events(test_session_factory):
    # Insert unpublished events
    async with test_session_factory() as session:
        evt1 = OutboxEventModel(
            event_id="evt-1",
            topic="alerts.normalized.v1",
            partition_key="fp-1",
            payload='{"event_id": "evt-1", "data": "payload-1"}',
            created_at=datetime.now(timezone.utc),
            published_at=None,
        )
        evt2 = OutboxEventModel(
            event_id="evt-2",
            topic="alerts.normalized.v1",
            partition_key="fp-2",
            payload='{"event_id": "evt-2", "data": "payload-2"}',
            created_at=datetime.now(timezone.utc),
            published_at=None,
        )
        await seed(session, [evt1, evt2])
        await flush(session)

    publisher = FakePublisher()
    worker = OutboxRelayWorker(session_factory=test_session_factory, publisher=publisher)

    # Run single relay pass
    published_count = await worker.process_batch(batch_size=10)
    assert published_count == 2
    assert len(publisher.published_events) == 2

    # Verify outbox rows now have published_at timestamp
    async with test_session_factory() as session:
        unpublished = await OutboxRepository.fetch_unpublished(session)
        assert len(unpublished) == 0

        stmt = select(OutboxEventModel).order_by(OutboxEventModel.event_id.asc())
        rows = list((await session.execute(stmt)).scalars().all())
        assert rows[0].published_at is not None
        assert rows[1].published_at is not None
