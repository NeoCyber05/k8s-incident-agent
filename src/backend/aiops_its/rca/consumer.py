import json
from typing import Optional
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aiops_its.alerts.events import AlertRaisedV1
from aiops_its.platform_kernel.database import get_session_factory
from aiops_its.platform_kernel.events import EventEnvelope
from aiops_its.platform_kernel.messaging import InboxRepository
from aiops_its.platform_kernel.observability import get_logger
from aiops_its.rca.domain import RcaRun
from aiops_its.rca.repository import RcaRepository

logger = get_logger("aiops_its.rca.consumer")


class RcaConsumer:
    CONSUMER_NAME = "rca-worker"

    def __init__(self, session_factory: Optional[async_sessionmaker[AsyncSession]] = None):
        self.session_factory = session_factory or get_session_factory()

    async def handle_envelope(self, envelope: EventEnvelope[AlertRaisedV1] | EventEnvelope[dict]) -> bool:
        event_id = envelope.event_id
        event_type = envelope.event_type

        # Parse data if raw dict
        data = envelope.data
        if isinstance(data, dict):
            alert_id = data.get("alert_id")
            if not alert_id:
                return False
        else:
            alert_id = data.alert_id

        async with self.session_factory() as session:
            # 1. Claim inbox for idempotency
            claimed = await InboxRepository.claim(session, self.CONSUMER_NAME, event_id)
            if not claimed:
                logger.info(f"Duplicate event {event_id} already processed by {self.CONSUMER_NAME}, skipping.")
                return False

            # 2. Check if RCA run already exists for this alert
            rca_repo = RcaRepository(session)
            existing_run = await rca_repo.get_latest_run_for_alert(alert_id)
            if existing_run is None:
                # Create initial RCA run (analysis_version=1, QUEUED)
                new_run = RcaRun.create(alert_id=alert_id, analysis_version=1)
                await rca_repo.save_run(new_run)
                logger.info(f"Created RCA run {new_run.id} for alert {alert_id}")

            # 3. Commit inbox claim and RCA run in single transaction
            await session.commit()
            return True
