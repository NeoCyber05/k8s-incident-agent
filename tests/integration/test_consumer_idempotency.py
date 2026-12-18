from datetime import datetime, timezone
import pytest
pytest.importorskip("sqlalchemy")
from tests.mongo_seed import flush
from k8s_incident_agent.platform_kernel.mongo import commit_unit
from sqlalchemy import func, select

from k8s_incident_agent.alerts.domain import AlertRecord
from k8s_incident_agent.alerts.events import AlertRaisedV1
from k8s_incident_agent.alerts.repository import AlertRepository
from k8s_incident_agent.platform_kernel.database import InboxEventModel
from k8s_incident_agent.platform_kernel.events import EventEnvelope
from k8s_incident_agent.rca.consumer import RcaConsumer
from k8s_incident_agent.rca.persistence import RcaRunModel


@pytest.fixture
async def test_session_factory(mongo_session_factory):
    factory = mongo_session_factory
    yield factory



@pytest.mark.asyncio
async def test_duplicate_alert_event_creates_one_rca_run(test_session_factory):
    # Setup alert in database
    alert_id = "alert-101"
    async with test_session_factory() as session:
        alert = AlertRecord.raise_alert(
            fingerprint="fp-101",
            alert_name="HighErrorRate",
            service="sample-service",
            environment="development",
            severity="critical",
            starts_at=datetime.now(timezone.utc),
        )
        alert.id = alert_id
        await AlertRepository(session).save(alert)
        await flush(session)

    envelope = EventEnvelope[AlertRaisedV1](
        event_id="evt-alert-raised-101",
        event_type="alerts.normalized.v1",
        partition_key="fp-101",
        data=AlertRaisedV1(
            alert_id=alert_id,
            fingerprint="fp-101",
            alert_name="HighErrorRate",
            service="sample-service",
            environment="development",
            severity="critical",
            starts_at=datetime.now(timezone.utc),
        ),
    )

    consumer = RcaConsumer(session_factory=test_session_factory)

    # First delivery
    handled1 = await consumer.handle_envelope(envelope)
    assert handled1 is True

    # Second delivery (at-least-once replay)
    handled2 = await consumer.handle_envelope(envelope)
    assert handled2 is False  # Already processed

    # Verify counts in DB
    async with test_session_factory() as session:
        run_count = (await session.execute(select(func.count(RcaRunModel.id)))).scalar_one()
        assert run_count == 1

        inbox_count = (
            await session.execute(
                select(func.count(InboxEventModel.event_id)).where(
                    InboxEventModel.consumer == "rca-worker",
                    InboxEventModel.event_id == "evt-alert-raised-101",
                )
            )
        ).scalar_one()
        assert inbox_count == 1
