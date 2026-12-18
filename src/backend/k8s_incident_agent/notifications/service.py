from collections.abc import Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
from typing import Any, Optional
import uuid
from pymongo.asynchronous.database import AsyncDatabase

from k8s_incident_agent.alerts.repository import AlertRepository
from k8s_incident_agent.notifications.domain import (
    NotificationAttempt,
    NotificationChannel,
    NotificationPhase,
    NotificationState,
    NotificationThread,
    compute_scheduled_retry,
)
from k8s_incident_agent.notifications.repository import NotificationRepository
from k8s_incident_agent.notifications.telegram import (
    ALERT_PARSE_MODE,
    TelegramClient,
    TelegramDeliveryReceipt,
    build_alert_keyboard,
    format_enrichment_message,
    format_initial_message,
    format_resolved_message,
    format_telegram_message,
)
from k8s_incident_agent.notifications.oncall import OnCallClient, OnCallDeliveryReceipt, format_oncall_payload
from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.platform_kernel.observability import get_logger
from k8s_incident_agent.providers.contracts import InvocationContext, ProviderCapability, ProviderError
from k8s_incident_agent.rca.domain import RcaState
from k8s_incident_agent.rca.repository import RcaRepository
from k8s_incident_agent.platform_kernel.mongo import commit_unit, rollback_unit

logger = get_logger("k8s_incident_agent.notifications.service")

MAX_DELIVERY_ATTEMPTS = settings.NOTIFICATION_MAX_ATTEMPTS


def sanitize_error(error: Optional[str]) -> Optional[str]:
    """Sanitize and redact sensitive information from error strings."""
    if not error:
        return error
    sanitized = str(error)
    if settings.TELEGRAM_BOT_TOKEN:
        sanitized = sanitized.replace(settings.TELEGRAM_BOT_TOKEN, "[REDACTED]")
    try:
        from k8s_incident_agent.rca.evidence import redact_sensitive_text
        sanitized = redact_sensitive_text(sanitized)
    except Exception:
        pass
    return sanitized[:1000]


@dataclass
class _GatewayReceipt:
    provider_message_id: Optional[str]
    status: str
    error: Optional[str] = None
    retry_after: Optional[float] = None


class NotificationService:
    def __init__(
        self,
        session_factory: Optional[Any] = None,
        db: Optional[AsyncDatabase] = None,
        telegram_client: Optional[TelegramClient] = None,
        oncall_client: Optional[OnCallClient] = None,
        provider_gateway: Optional[Any] = None,
        now_fn: Optional[Callable[[], datetime]] = None,
    ):
        self.session_factory = session_factory
        self.db = db
        self.telegram_client = telegram_client or TelegramClient()
        self.oncall_client = oncall_client or OnCallClient()
        self.provider_gateway = provider_gateway
        self._now_fn = now_fn or (lambda: datetime.now(timezone.utc))

    @asynccontextmanager
    async def _get_context(self):
        if self.db is not None:
            yield self.db
        elif self.session_factory is not None:
            res = self.session_factory()
            if hasattr(res, "__aenter__"):
                async with res as session:
                    yield session
            elif hasattr(res, "__await__"):
                yield await res
            else:
                yield res
        else:
            from k8s_incident_agent.platform_kernel.mongo import get_mongo_database
            yield get_mongo_database()

    async def _commit(self, session_or_db: Any) -> None:
        await commit_unit(session_or_db)

    async def _rollback(self, session_or_db: Any) -> None:
        await rollback_unit(session_or_db)

    def _now(self) -> datetime:
        now = self._now_fn()
        if now.tzinfo is None:
            return now.replace(tzinfo=timezone.utc)
        return now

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

        async with self._get_context() as session:
            alert_repo = AlertRepository(session)
            rca_repo = RcaRepository(session)
            notif_repo = NotificationRepository(session)

            alert = await alert_repo.get_by_id(alert_id)
            if not alert:
                raise ValueError(f"Alert {alert_id} not found")

            run = await rca_repo.get_run_by_id(run_id)
            if not run or run.state != RcaState.COMPLETED or not run.report:
                raise ValueError(f"Completed RCA report not found for run {run_id}")

            new_dedup_key = f"{channel.value}:{alert_id}:{run_id}:{NotificationPhase.INITIAL.value}:1:v1"
            legacy_dedup_key = f"{channel.value}:{alert_id}:{run_id}:v1"
            enrich_dedup_key = f"{channel.value}:{alert_id}:{run_id}:{NotificationPhase.ENRICHMENT.value}:1:v1"
            attempt = (
                await notif_repo.get_by_dedup_key(new_dedup_key)
                or await notif_repo.get_by_dedup_key(legacy_dedup_key)
                or await notif_repo.get_by_dedup_key(enrich_dedup_key)
            )
            if attempt is None:
                attempt = NotificationAttempt.create(
                    channel=channel,
                    alert_id=alert_id,
                    run_id=run_id,
                    phase=NotificationPhase.ENRICHMENT if (run and run.report) else NotificationPhase.INITIAL,
                    template_version="v1",
                )
                await notif_repo.save(attempt)
                await self._commit(session)

            if attempt.state in (NotificationState.SENT, NotificationState.FAILED, NotificationState.SUPERSEDED):
                return attempt

            if attempt.state == NotificationState.SENDING:
                # Another worker already owns the committed claim.
                return attempt

            claimed = await notif_repo.claim_by_id(attempt.id)
            if claimed is None:
                current = await notif_repo.get_by_id(attempt.id)
                return current or attempt
            attempt_id = claimed.id
            claim_token = claimed.claim_token

        return await self.deliver_attempt(attempt_id, chat_id=chat_id, claim_token=claim_token)

    async def deliver_attempt(
        self,
        attempt_id: str,
        chat_id: Optional[str] = None,
        claim_token: Optional[str] = None,
    ) -> Optional[NotificationAttempt]:
        """Deliver a claimed attempt and persist its terminal/retry state."""
        target_chat_id = chat_id or settings.TELEGRAM_CHAT_ID

        async with self._get_context() as session:
            notif_repo = NotificationRepository(session)
            attempt = await notif_repo.get_by_id(attempt_id)
            if not attempt:
                raise ValueError(f"Notification attempt {attempt_id} not found")

            effective_token = claim_token or attempt.claim_token

            if attempt.state in (NotificationState.PENDING, NotificationState.RETRYING):
                claimed = await notif_repo.claim_by_id(attempt_id)
                if claimed is None:
                    current = await notif_repo.get_by_id(attempt_id)
                    if current is None:
                        raise ValueError(f"Notification attempt {attempt_id} not found")
                    return current
                attempt = claimed
                effective_token = claimed.claim_token

            if attempt.state in (NotificationState.SENT, NotificationState.FAILED, NotificationState.SUPERSEDED):
                return attempt

            if attempt.state != NotificationState.SENDING:
                return attempt

            if effective_token and attempt.claim_token and attempt.claim_token != effective_token:
                logger.warning(
                    f"Notification attempt {attempt_id} claim token stale before send "
                    f"(expected {effective_token}, got {attempt.claim_token})"
                )
                return None

            alert = await AlertRepository(session).get_by_id(attempt.alert_id)
            run = await RcaRepository(session).get_run_by_id(attempt.run_id)
            now = self._now()

            if not alert:
                err_msg = sanitize_error(f"Alert {attempt.alert_id} not found") or "Alert not found"
                if effective_token:
                    fenced_ok = await notif_repo.complete_attempt_fenced(
                        attempt_id=attempt_id,
                        claim_token=effective_token,
                        state=NotificationState.FAILED,
                        now=now,
                        last_error=err_msg,
                    )
                    if fenced_ok:
                        await self._commit(session)
                        attempt.state = NotificationState.FAILED
                        attempt.last_error = err_msg
                        attempt.claim_token = None
                        attempt.claimed_by = None
                        attempt.claimed_at = None
                        attempt.lease_expires_at = None
                        attempt.updated_at = now
                        return attempt
                    else:
                        await self._rollback(session)
                        return None
                else:
                    attempt.mark_failed(err_msg)
                    await notif_repo.save(attempt)
                    await self._commit(session)
                    return attempt

            if attempt.phase == NotificationPhase.ENRICHMENT:
                if not run or run.state != RcaState.COMPLETED or not run.report:
                    err_msg = sanitize_error("Completed RCA report not found") or "Completed RCA report not found"
                    if effective_token:
                        fenced_ok = await notif_repo.complete_attempt_fenced(
                            attempt_id=attempt_id,
                            claim_token=effective_token,
                            state=NotificationState.FAILED,
                            now=now,
                            last_error=err_msg,
                        )
                        if fenced_ok:
                            await self._commit(session)
                            attempt.state = NotificationState.FAILED
                            attempt.last_error = err_msg
                            attempt.claim_token = None
                            attempt.claimed_by = None
                            attempt.claimed_at = None
                            attempt.lease_expires_at = None
                            attempt.updated_at = now
                            return attempt
                        else:
                            await self._rollback(session)
                            return None
                    else:
                        attempt.mark_failed(err_msg)
                        await notif_repo.save(attempt)
                        await self._commit(session)
                        return attempt

            report = run.report if (run and run.state == RcaState.COMPLETED) else None

            if attempt.channel == NotificationChannel.TELEGRAM:
                if attempt.phase == NotificationPhase.INITIAL:
                    message_text = format_initial_message(alert)
                elif attempt.phase == NotificationPhase.ENRICHMENT:
                    message_text = format_enrichment_message(alert, report)  # type: ignore[arg-type]
                elif attempt.phase == NotificationPhase.RESOLVED:
                    message_text = format_resolved_message(alert, report)
                else:
                    message_text = (
                        format_enrichment_message(alert, report)  # type: ignore[arg-type]
                        if report
                        else format_initial_message(alert)
                    )
            elif attempt.channel == NotificationChannel.ONCALL:
                message_text = None
            else:
                err_msg = (
                    sanitize_error(f"Unsupported notification channel: {attempt.channel.value}")
                    or "Unsupported notification channel"
                )
                if effective_token:
                    fenced_ok = await notif_repo.complete_attempt_fenced(
                        attempt_id=attempt_id,
                        claim_token=effective_token,
                        state=NotificationState.FAILED,
                        now=now,
                        last_error=err_msg,
                    )
                    if fenced_ok:
                        await self._commit(session)
                        attempt.state = NotificationState.FAILED
                        attempt.last_error = err_msg
                        attempt.claim_token = None
                        attempt.claimed_by = None
                        attempt.claimed_at = None
                        attempt.lease_expires_at = None
                        attempt.updated_at = now
                        return attempt
                    else:
                        await self._rollback(session)
                        return None
                else:
                    attempt.mark_failed(err_msg)
                    await notif_repo.save(attempt)
                    await self._commit(session)
                    return attempt

            incident_session_id: str | None = None
            if attempt.channel == NotificationChannel.TELEGRAM and alert:
                from k8s_incident_agent.chat_sessions.repository import IncidentRepository, SessionRepository
                inc_repo = IncidentRepository(session)
                sess_repo = SessionRepository(session)
                incident_case = await inc_repo.get_current_for_alert(alert.id)
                if incident_case:
                    chat_session = await sess_repo.get_by_incident(incident_case.id)
                    if chat_session:
                        incident_session_id = chat_session.id

            content_checksum = (
                hashlib.sha256(message_text.encode("utf-8")).hexdigest()
                if message_text
                else None
            )

            thread = await notif_repo.get_thread(run_id=attempt.run_id, channel=attempt.channel)
            if thread is None and attempt.phase in (NotificationPhase.ENRICHMENT, NotificationPhase.RESOLVED):
                thread = await notif_repo.get_thread_by_alert(
                    alert_id=attempt.alert_id, channel=attempt.channel
                )

            is_edit = False
            target_message_id = None
            if (
                attempt.channel == NotificationChannel.TELEGRAM
                and thread is not None
                and thread.provider_message_id
            ):
                if attempt.phase in (NotificationPhase.ENRICHMENT, NotificationPhase.RESOLVED):
                    is_edit = True
                    target_message_id = thread.provider_message_id

        reply_markup = (
            build_alert_keyboard(
                alert,
                incident_session_id,
                resolved=attempt.phase == NotificationPhase.RESOLVED,
            )
            if attempt.channel == NotificationChannel.TELEGRAM
            else None
        )

        try:
            if self.provider_gateway is not None and getattr(settings, "PROVIDER_GATEWAY_ENABLED", False):
                capability = (
                    ProviderCapability.NOTIFY_TELEGRAM_SEND
                    if attempt.channel == NotificationChannel.TELEGRAM
                    else ProviderCapability.NOTIFY_ONCALL_SEND
                )
                if attempt.channel == NotificationChannel.TELEGRAM:
                    payload = {
                        "chat_id": target_chat_id,
                        "text": message_text or "",
                        "parse_mode": ALERT_PARSE_MODE,
                    }
                    if reply_markup is not None:
                        payload["reply_markup"] = reply_markup
                else:
                    payload = format_oncall_payload(alert, report)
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
                if is_edit and target_message_id and hasattr(self.telegram_client, "edit_message"):
                    try:
                        receipt = await self.telegram_client.edit_message(
                            chat_id=target_chat_id,
                            message_id=target_message_id,
                            text=message_text or "",
                            reply_markup=reply_markup,
                            parse_mode=ALERT_PARSE_MODE,
                        )
                    except TypeError as te:
                        if "unexpected keyword argument" in str(te):
                            receipt = await self.telegram_client.edit_message(
                                chat_id=target_chat_id,
                                message_id=target_message_id,
                                text=message_text or "",
                            )
                        else:
                            raise
                else:
                    try:
                        receipt = await self.telegram_client.send_message(
                            chat_id=target_chat_id,
                            text=message_text or "",
                            reply_markup=reply_markup,
                            parse_mode=ALERT_PARSE_MODE,
                        )
                    except TypeError as te:
                        if "unexpected keyword argument" in str(te):
                            receipt = await self.telegram_client.send_message(
                                chat_id=target_chat_id,
                                text=message_text or "",
                            )
                        else:
                            raise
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

        async with self._get_context() as session:
            notif_repo = NotificationRepository(session)
            attempt_to_update = await notif_repo.get_by_id(attempt_id)
            if not attempt_to_update:
                raise ValueError(f"Notification attempt {attempt_id} not found")

            if attempt_to_update.state in (NotificationState.SENT, NotificationState.FAILED, NotificationState.SUPERSEDED):
                return attempt_to_update

            receipt_id = (
                getattr(receipt, "provider_message_id", None)
                or getattr(receipt, "message_id", None)
                or getattr(receipt, "event_id", None)
            )
            now = self._now()

            next_available_at: Optional[datetime] = None
            if receipt.status == "SENT":
                next_state = NotificationState.SENT
                provider_msg_id = receipt_id or target_message_id or "accepted"
                err = None
            elif receipt.status == "FAILED":
                next_state = NotificationState.FAILED
                provider_msg_id = None
                err = sanitize_error(receipt.error or "Delivery failed")
            elif attempt_to_update.attempt >= settings.NOTIFICATION_MAX_ATTEMPTS:
                next_state = NotificationState.FAILED
                provider_msg_id = None
                raw_err = receipt.error
                err = sanitize_error(
                    f"Delivery retry budget exhausted: {raw_err}"
                    if raw_err
                    else "Delivery retry budget exhausted"
                )
            else:
                next_state = NotificationState.RETRYING
                provider_msg_id = None
                err = sanitize_error(receipt.error or "Delivery retrying")
                next_available_at = compute_scheduled_retry(
                    now,
                    attempt=attempt_to_update.attempt + 1,
                    retry_after=getattr(receipt, "retry_after", None),
                    base=settings.NOTIFICATION_RETRY_BASE_SECONDS,
                    cap=settings.NOTIFICATION_RETRY_CAP_SECONDS,
                )

            if next_state == NotificationState.SENT and attempt_to_update.channel == NotificationChannel.TELEGRAM:
                final_msg_id = provider_msg_id if provider_msg_id != "accepted" else None
                current_thread = await notif_repo.get_thread(
                    run_id=attempt_to_update.run_id, channel=attempt_to_update.channel
                )
                if current_thread is None and attempt_to_update.phase in (
                    NotificationPhase.ENRICHMENT,
                    NotificationPhase.RESOLVED,
                ):
                    current_thread = await notif_repo.get_thread_by_alert(
                        alert_id=attempt_to_update.alert_id, channel=attempt_to_update.channel
                    )

                if current_thread is None:
                    current_thread = NotificationThread(
                        id=str(uuid.uuid4()),
                        alert_id=attempt_to_update.alert_id,
                        run_id=attempt_to_update.run_id,
                        channel=attempt_to_update.channel,
                        chat_id=target_chat_id,
                        provider_message_id=final_msg_id,
                        current_phase=attempt_to_update.phase,
                        content_checksum=content_checksum,
                        created_at=now,
                        updated_at=now,
                    )
                else:
                    if final_msg_id:
                        current_thread.provider_message_id = final_msg_id
                    current_thread.current_phase = attempt_to_update.phase
                    current_thread.content_checksum = content_checksum
                    current_thread.chat_id = target_chat_id
                    current_thread.updated_at = now

                await notif_repo.save_thread(current_thread)

                if final_msg_id and target_chat_id:
                    from k8s_incident_agent.chat_sessions.domain import BindingKind
                    from k8s_incident_agent.chat_sessions.repository import (
                        IncidentRepository,
                        SessionRepository,
                    )

                    inc_repo = IncidentRepository(session)
                    sess_repo = SessionRepository(session)
                    incident_case = await inc_repo.get_current_for_alert(attempt_to_update.alert_id)
                    if incident_case:
                        chat_session = await sess_repo.get_by_incident(incident_case.id)
                        if chat_session:
                            await sess_repo.add_binding(
                                session_id=chat_session.id,
                                chat_id=str(target_chat_id),
                                message_id=str(final_msg_id),
                                kind=BindingKind.ALERT_NOTIFICATION,
                                notification_thread_id=current_thread.id,
                                now=now,
                            )

            if effective_token:
                fenced_ok = await notif_repo.complete_attempt_fenced(
                    attempt_id=attempt_id,
                    claim_token=effective_token,
                    state=next_state,
                    now=now,
                    provider_message_id=provider_msg_id,
                    last_error=err,
                    available_at=next_available_at if next_state == NotificationState.RETRYING else None,
                )
                if not fenced_ok:
                    logger.warning(
                        f"Notification attempt {attempt_id} update fenced out (claim token stale)"
                    )
                    await self._rollback(session)
                    return None

                await self._commit(session)
                attempt_to_update.state = next_state
                attempt_to_update.claim_token = None
                attempt_to_update.claimed_by = None
                attempt_to_update.claimed_at = None
                attempt_to_update.lease_expires_at = None
                attempt_to_update.updated_at = now
                if next_state == NotificationState.RETRYING and next_available_at is not None:
                    attempt_to_update.available_at = next_available_at
                if provider_msg_id:
                    attempt_to_update.provider_message_id = provider_msg_id
                if err:
                    attempt_to_update.last_error = err
                return attempt_to_update
            else:
                if next_state == NotificationState.SENT:
                    attempt_to_update.mark_sent(provider_msg_id or "accepted")
                elif next_state == NotificationState.FAILED:
                    attempt_to_update.mark_failed(err or "Delivery failed")
                else:
                    attempt_to_update.mark_retrying(err or "Delivery retrying", available_at=next_available_at)
                await notif_repo.save(attempt_to_update)
                await self._commit(session)
                return attempt_to_update
