from typing import Optional
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from vietops.alerts.repository import AlertRepository
from vietops.notifications.domain import NotificationAttempt, NotificationChannel, NotificationState
from vietops.notifications.repository import NotificationRepository
from vietops.notifications.telegram import (
    TelegramClient,
    TelegramDeliveryReceipt,
    format_telegram_message,
)
from vietops.platform_kernel.config import settings
from vietops.platform_kernel.database import get_session_factory
from vietops.platform_kernel.observability import get_logger
from vietops.rca.domain import RcaState
from vietops.rca.repository import RcaRepository

logger = get_logger("vietops.notifications.service")

MAX_DELIVERY_ATTEMPTS = 3


class NotificationService:
    def __init__(
        self,
        session_factory: Optional[async_sessionmaker[AsyncSession]] = None,
        telegram_client: Optional[TelegramClient] = None,
    ):
        self.session_factory = session_factory or get_session_factory()
        self.telegram_client = telegram_client or TelegramClient()

    async def dispatch_notification(
        self,
        alert_id: str,
        run_id: str,
        chat_id: Optional[str] = None,
    ) -> NotificationAttempt:
        """Legacy entry point that creates/deduplicates then claims an attempt."""
        async with self.session_factory() as session:
            alert_repo = AlertRepository(session)
            rca_repo = RcaRepository(session)
            notif_repo = NotificationRepository(session)

            alert = await alert_repo.get_by_id(alert_id)
            if not alert:
                raise ValueError(f"Alert {alert_id} not found")

            run = await rca_repo.get_run_by_id(run_id)
            if not run or run.state != RcaState.COMPLETED or not run.report:
                raise ValueError(f"Completed RCA report not found for run {run_id}")

            dedup_key = f"TELEGRAM:{alert_id}:{run_id}:v1"
            attempt = await notif_repo.get_by_dedup_key(dedup_key)
            if attempt is None:
                attempt = NotificationAttempt.create(
                    channel=NotificationChannel.TELEGRAM,
                    alert_id=alert_id,
                    run_id=run_id,
                    template_version="v1",
                )
                await notif_repo.save(attempt)
                await session.commit()

            if attempt.state in (NotificationState.SENT, NotificationState.FAILED):
                return attempt

            if attempt.state == NotificationState.SENDING:
                # Another worker already owns the committed claim.
                return attempt

            claimed = await notif_repo.claim_by_id(attempt.id)
            if claimed is None:
                current = await notif_repo.get_by_id(attempt.id)
                return current or attempt
            attempt_id = claimed.id

        return await self.deliver_attempt(attempt_id, chat_id=chat_id)

    async def deliver_attempt(
        self,
        attempt_id: str,
        chat_id: Optional[str] = None,
    ) -> NotificationAttempt:
        """Deliver a claimed attempt and persist its terminal/retry state."""
        target_chat_id = chat_id or settings.TELEGRAM_CHAT_ID

        async with self.session_factory() as session:
            notif_repo = NotificationRepository(session)
            attempt = await notif_repo.get_by_id(attempt_id)
            if not attempt:
                raise ValueError(f"Notification attempt {attempt_id} not found")

            if attempt.state in (NotificationState.PENDING, NotificationState.RETRYING):
                claimed = await notif_repo.claim_by_id(attempt_id)
                if claimed is None:
                    current = await notif_repo.get_by_id(attempt_id)
                    if current is None:
                        raise ValueError(f"Notification attempt {attempt_id} not found")
                    return current
                attempt = claimed

            if attempt.state in (NotificationState.SENT, NotificationState.FAILED):
                return attempt

            if attempt.state != NotificationState.SENDING:
                return attempt

            alert = await AlertRepository(session).get_by_id(attempt.alert_id)
            run = await RcaRepository(session).get_run_by_id(attempt.run_id)
            if not alert or not run or run.state != RcaState.COMPLETED or not run.report:
                attempt.mark_failed("Completed RCA report not found")
                await notif_repo.save(attempt)
                await session.commit()
                return attempt

            message_text = format_telegram_message(alert, run.report)

        try:
            receipt = await self.telegram_client.send_message(
                chat_id=target_chat_id,
                text=message_text,
            )
        except Exception as ex:
            logger.error(f"Telegram network error: {ex}")
            receipt = TelegramDeliveryReceipt(
                message_id=None,
                status="RETRYING",
                error=f"Network error: {str(ex)}",
            )

        async with self.session_factory() as session:
            notif_repo = NotificationRepository(session)
            attempt_to_update = await notif_repo.get_by_id(attempt_id)
            if not attempt_to_update:
                raise ValueError(f"Notification attempt {attempt_id} not found")

            if attempt_to_update.state in (NotificationState.SENT, NotificationState.FAILED):
                return attempt_to_update

            if receipt.status == "SENT":
                attempt_to_update.mark_sent(receipt.message_id or "unknown")
            elif receipt.status == "FAILED":
                attempt_to_update.mark_failed(receipt.error or "Delivery failed")
            elif attempt_to_update.attempt + 1 >= MAX_DELIVERY_ATTEMPTS:
                attempt_to_update.mark_failed(receipt.error or "Delivery retry budget exhausted")
            else:
                attempt_to_update.mark_retrying(receipt.error or "Delivery retrying")

            await notif_repo.save(attempt_to_update)
            await session.commit()
            return attempt_to_update
