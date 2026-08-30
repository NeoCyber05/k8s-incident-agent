import asyncio
from typing import Optional
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aiops_its.notifications.consumer import NotificationConsumer
from aiops_its.notifications.domain import NotificationAttempt, NotificationChannel
from aiops_its.notifications.repository import (
    DEFAULT_CLAIM_LEASE_SECONDS,
    NotificationRepository,
)
from aiops_its.notifications.service import NotificationService
from aiops_its.notifications.telegram import TelegramClient
from aiops_its.notifications.oncall import OnCallClient
from aiops_its.platform_kernel.database import get_session_factory
from aiops_its.platform_kernel.events import EventEnvelope
from aiops_its.platform_kernel.observability import get_logger

logger = get_logger("aiops_its.notification_worker")


class NotificationWorker:
    def __init__(
        self,
        session_factory: Optional[async_sessionmaker[AsyncSession]] = None,
        telegram_client: Optional[TelegramClient] = None,
        oncall_client: Optional[OnCallClient] = None,
    ):
        self.session_factory = session_factory or get_session_factory()
        self.consumer = NotificationConsumer(session_factory=self.session_factory)
        self.service = NotificationService(
            session_factory=self.session_factory,
            telegram_client=telegram_client,
            oncall_client=oncall_client,
        )
        self._claims_recovered = False

    async def recover_stale_claims(
        self,
        lease_seconds: int = DEFAULT_CLAIM_LEASE_SECONDS,
    ) -> int:
        async with self.session_factory() as session:
            recovered = await NotificationRepository(session).recover_stale_claims(lease_seconds)
        self._claims_recovered = True
        if recovered:
            logger.info(f"Requeued {recovered} stale notification claims")
        return recovered

    async def process_notification_envelope(self, envelope: EventEnvelope[dict]) -> None:
        """Compatibility adapter for historical outbox/inbox deliveries."""
        claimed = await self.consumer.handle_envelope(envelope)
        if not claimed:
            return

        data = envelope.data
        alert_id = data.get("alert_id")
        run_id = data.get("run_id")

        if alert_id and run_id:
            logger.info(f"Dispatching notification for alert {alert_id}, run {run_id}")
            channel = NotificationChannel(
                str(data.get("channel", NotificationChannel.TELEGRAM.value)).upper()
            )
            await self.service.dispatch_notification(
                alert_id=alert_id,
                run_id=run_id,
                channel=channel,
            )

    async def process_next(self) -> Optional[NotificationAttempt]:
        """Claim and deliver the oldest pending/retrying attempt."""
        if not self._claims_recovered:
            await self.recover_stale_claims()

        async with self.session_factory() as session:
            attempt = await NotificationRepository(session).claim_next_pending()

        if attempt is None:
            return None

        logger.info(f"Dispatching notification attempt {attempt.id}")
        return await self.service.deliver_attempt(attempt.id)

    async def run_loop(self, poll_interval_seconds: float = 1.0) -> None:
        logger.info("Starting notification worker polling loop")
        await self.recover_stale_claims()
        while True:
            try:
                processed = await self.process_next()
                if processed is None:
                    await asyncio.sleep(poll_interval_seconds)
            except asyncio.CancelledError:
                raise
            except Exception as ex:
                logger.exception(f"Notification worker polling pass failed: {ex}")
                await asyncio.sleep(poll_interval_seconds)


async def main():
    worker = NotificationWorker()
    await worker.run_loop()


if __name__ == "__main__":
    asyncio.run(main())
