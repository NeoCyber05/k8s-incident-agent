from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aiops_its.alerts.repository import AlertRepository
from aiops_its.notifications.domain import NotificationAttempt, NotificationChannel, NotificationState
from aiops_its.notifications.repository import NotificationRepository
from aiops_its.notifications.telegram import (
    TelegramClient,
    TelegramDeliveryReceipt,
    format_telegram_message,
)
from aiops_its.notifications.oncall import OnCallClient, OnCallDeliveryReceipt, format_oncall_payload
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.database import get_session_factory
from aiops_its.platform_kernel.observability import get_logger
from aiops_its.providers.contracts import InvocationContext, ProviderCapability, ProviderError
from aiops_its.rca.domain import RcaState
from aiops_its.rca.repository import RcaRepository

logger = get_logger("aiops_its.notifications.service")

MAX_DELIVERY_ATTEMPTS = 3


@dataclass
class _GatewayReceipt:
    provider_message_id: Optional[str]
    status: str
    error: Optional[str] = None


class NotificationService:
    def __init__(
        self,
        session_factory: Optional[async_sessionmaker[AsyncSession]] = None,
        telegram_client: Optional[TelegramClient] = None,
        oncall_client: Optional[OnCallClient] = None,
        provider_gateway: Optional[Any] = None,
    ):
        self.session_factory = session_factory or get_session_factory()
        self.telegram_client = telegram_client or TelegramClient()
        self.oncall_client = oncall_client or OnCallClient()
        self.provider_gateway = provider_gateway

    async def dispatch_notification(
        self,
        alert_id: str,
        run_id: str,
        chat_id: Optional[str] = None,
        channel: NotificationChannel = NotificationChannel.TELEGRAM,
    ) -> NotificationAttempt:
        """Legacy entry point that creates/deduplicates then claims an attempt."""
        if not isinstance(channel, NotificationChannel):
            try:
                channel = NotificationChannel(str(channel).upper())
            except ValueError as exc:
                raise ValueError(f"Unsupported notification channel: {channel}") from exc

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

            dedup_key = f"{channel.value}:{alert_id}:{run_id}:v1"
            attempt = await notif_repo.get_by_dedup_key(dedup_key)
            if attempt is None:
                attempt = NotificationAttempt.create(
                    channel=channel,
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

            report = run.report
            if attempt.channel == NotificationChannel.TELEGRAM:
                message_text = format_telegram_message(alert, report)
            elif attempt.channel == NotificationChannel.ONCALL:
                message_text = None
            else:
                attempt.mark_failed(f"Unsupported notification channel: {attempt.channel.value}")
                await notif_repo.save(attempt)
                await session.commit()
                return attempt

        try:
            if self.provider_gateway is not None and getattr(settings, "PROVIDER_GATEWAY_ENABLED", False):
                capability = (
                    ProviderCapability.NOTIFY_TELEGRAM_SEND
                    if attempt.channel == NotificationChannel.TELEGRAM
                    else ProviderCapability.NOTIFY_ONCALL_SEND
                )
                payload = (
                    {"chat_id": target_chat_id, "text": message_text or ""}
                    if attempt.channel == NotificationChannel.TELEGRAM
                    else format_oncall_payload(alert, report)
                )
                context = InvocationContext(
                    invocation_id=f"notification-{attempt.id}",
                    correlation_id=f"rca-{attempt.run_id}",
                    deadline_at=datetime.now(timezone.utc)
                    + timedelta(seconds=10),
                )
                result = await self.provider_gateway.invoke(
                    capability,
                    "send",
                    payload,
                    context,
                )
                value = result.value if isinstance(result.value, dict) else {}
                receipt = _GatewayReceipt(
                    provider_message_id=str(
                        value.get("message_id")
                        or value.get("event_id")
                        or value.get("id")
                        or "accepted"
                    ),
                    status=str(value.get("status", "SENT")).upper(),
                    error=value.get("error"),
                )
            elif attempt.channel == NotificationChannel.TELEGRAM:
                receipt = await self.telegram_client.send_message(
                    chat_id=target_chat_id,
                    text=message_text or "",
                )
            else:
                receipt = await self.oncall_client.send_incident(alert, report)
        except ProviderError as ex:
            logger.error(f"{attempt.channel.value} provider error: {ex}")
            receipt = _GatewayReceipt(
                provider_message_id=None,
                status="RETRYING" if ex.retryable else "FAILED",
                error=str(ex),
            )
        except Exception as ex:
            logger.error(f"{attempt.channel.value} network error: {ex}")
            if attempt.channel == NotificationChannel.TELEGRAM:
                receipt = TelegramDeliveryReceipt(
                    message_id=None,
                    status="RETRYING",
                    error=f"Network error: {str(ex)}",
                )
            else:
                receipt = OnCallDeliveryReceipt(
                    event_id=None,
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

            receipt_id = (
                getattr(receipt, "provider_message_id", None)
                or getattr(receipt, "message_id", None)
                or getattr(receipt, "event_id", None)
            )
            if receipt.status == "SENT":
                attempt_to_update.mark_sent(receipt_id or "accepted")
            elif receipt.status == "FAILED":
                attempt_to_update.mark_failed(receipt.error or "Delivery failed")
            elif attempt_to_update.attempt + 1 >= MAX_DELIVERY_ATTEMPTS:
                attempt_to_update.mark_failed(receipt.error or "Delivery retry budget exhausted")
            else:
                attempt_to_update.mark_retrying(receipt.error or "Delivery retrying")

            await notif_repo.save(attempt_to_update)
            await session.commit()
            return attempt_to_update
