from __future__ import annotations

from typing import Any, Dict, Optional

from pymongo.asynchronous.client_session import AsyncClientSession
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import DuplicateKeyError

from k8s_incident_agent.notifications.domain import NotificationAttempt, NotificationChannel
from k8s_incident_agent.notifications.repository import NotificationRepository
from k8s_incident_agent.platform_kernel.events import EventEnvelope
from k8s_incident_agent.platform_kernel.mongo import open_db
from k8s_incident_agent.platform_kernel.mongo_messaging import MongoInboxRepository
from k8s_incident_agent.platform_kernel.mongo_transactions import run_transaction
from k8s_incident_agent.platform_kernel.observability import get_logger

logger = get_logger("k8s_incident_agent.notifications.consumer")


class NotificationConsumer:
    CONSUMER_NAME = "notification-worker"

    def __init__(
        self,
        session_factory: Any = None,
        db: Optional[AsyncDatabase] = None,
    ):
        # Either may be given; with neither, the process-wide database is used.
        self.db = db
        self.session_factory = session_factory

    async def handle_envelope(self, envelope: EventEnvelope[Dict[str, Any]]) -> bool:
        event_id = envelope.event_id
        data = envelope.data

        alert_id = data.get("alert_id")
        run_id = data.get("run_id")
        if not alert_id or not run_id:
            logger.warning(f"Malformed notification request data: {data}")
            return False

        try:
            channel = NotificationChannel(str(data.get("channel", NotificationChannel.TELEGRAM.value)).upper())
        except ValueError:
            logger.warning(f"Unsupported notification channel in request: {data.get('channel')}")
            return False

        async with open_db(self.db if self.db is not None else self.session_factory) as db:

            async def consume(session: AsyncClientSession) -> bool:
                # Inbox marker and attempt commit together; a replay raises DuplicateKeyError.
                await MongoInboxRepository(db).claim(self.CONSUMER_NAME, event_id, session=session)
                notif_repo = NotificationRepository(db)
                dedup_key = f"{channel.value}:{alert_id}:{run_id}:v1"
                if await notif_repo.get_by_dedup_key(dedup_key) is None:
                    attempt = NotificationAttempt.create(
                        channel=channel,
                        alert_id=alert_id,
                        run_id=run_id,
                        template_version="v1",
                    )
                    await notif_repo.save(attempt, session=session)
                    logger.info(f"Created notification attempt for alert {alert_id}, run {run_id}")
                return True

            try:
                return await run_transaction(db, consume)
            except DuplicateKeyError:
                logger.info(f"Duplicate event {event_id} already processed by {self.CONSUMER_NAME}, skipping.")
                return False
