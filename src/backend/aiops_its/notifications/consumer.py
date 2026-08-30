import json
from typing import Any, Dict, Optional
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aiops_its.notifications.domain import NotificationAttempt, NotificationChannel
from aiops_its.notifications.repository import NotificationRepository
from aiops_its.platform_kernel.database import get_session_factory
from aiops_its.platform_kernel.events import EventEnvelope
from aiops_its.platform_kernel.messaging import InboxRepository
from aiops_its.platform_kernel.observability import get_logger

logger = get_logger("aiops_its.notifications.consumer")


class NotificationConsumer:
    CONSUMER_NAME = "notification-worker"

    def __init__(self, session_factory: Optional[async_sessionmaker[AsyncSession]] = None):
        self.session_factory = session_factory or get_session_factory()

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

        async with self.session_factory() as session:
            # 1. Claim inbox for idempotency
            claimed = await InboxRepository.claim(session, self.CONSUMER_NAME, event_id)
            if not claimed:
                logger.info(f"Duplicate event {event_id} already processed by {self.CONSUMER_NAME}, skipping.")
                return False

            # 2. Check if notification attempt already exists
            notif_repo = NotificationRepository(session)
            dedup_key = f"{channel.value}:{alert_id}:{run_id}:v1"
            existing_attempt = await notif_repo.get_by_dedup_key(dedup_key)

            if existing_attempt is None:
                new_attempt = NotificationAttempt.create(
                    channel=channel,
                    alert_id=alert_id,
                    run_id=run_id,
                    template_version="v1",
                )
                await notif_repo.save(new_attempt)
                logger.info(f"Created notification attempt for alert {alert_id}, run {run_id}")

            # 3. Commit inbox and notification attempt atomically
            await session.commit()
            return True
