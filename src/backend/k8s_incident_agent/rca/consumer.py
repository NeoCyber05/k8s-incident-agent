from __future__ import annotations

from typing import Any, Optional

from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import DuplicateKeyError

from k8s_incident_agent.alerts.events import AlertRaisedV1
from k8s_incident_agent.platform_kernel.events import EventEnvelope
from k8s_incident_agent.platform_kernel.mongo import open_db
from k8s_incident_agent.platform_kernel.mongo_messaging import MongoInboxRepository
from k8s_incident_agent.platform_kernel.observability import get_logger
from k8s_incident_agent.rca.domain import RcaRun
from k8s_incident_agent.rca.repository import RcaRepository

logger = get_logger("k8s_incident_agent.rca.consumer")


class RcaConsumer:
    CONSUMER_NAME = "rca-worker"

    def __init__(
        self,
        session_factory: Any = None,
        db: Optional[AsyncDatabase] = None,
    ):
        # Either may be given; with neither, the process-wide database is used.
        self.db = db
        self.session_factory = session_factory

    async def handle_envelope(self, envelope: EventEnvelope[AlertRaisedV1] | EventEnvelope[dict]) -> bool:
        event_id = envelope.event_id
        data = envelope.data
        if isinstance(data, dict):
            alert_id = data.get("alert_id")
            if not alert_id:
                return False
        else:
            alert_id = data.alert_id

        async with open_db(self.db if self.db is not None else self.session_factory) as db:
            try:
                # Inbox marker first: a replayed event stops here.
                await MongoInboxRepository(db).claim(self.CONSUMER_NAME, event_id)
            except DuplicateKeyError:
                logger.info(f"Duplicate event {event_id} already processed by {self.CONSUMER_NAME}, skipping.")
                return False

            rca_repo = RcaRepository(db)
            existing_run = await rca_repo.get_latest_run_for_alert(alert_id)
            if existing_run is None:
                new_run = RcaRun.create(alert_id=alert_id, analysis_version=1)
                await rca_repo.save_run(new_run)
                logger.info(f"Created RCA run {new_run.id} for alert {alert_id}")
            return True
