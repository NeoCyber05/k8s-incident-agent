import asyncio
from collections.abc import Callable
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timezone
import time
from typing import Any, Optional
import uuid

import prometheus_client
from pymongo.asynchronous.database import AsyncDatabase

from k8s_incident_agent.notifications.consumer import NotificationConsumer
from k8s_incident_agent.notifications.domain import NotificationAttempt, NotificationChannel, NotificationState
from k8s_incident_agent.notifications.oncall import OnCallClient
from k8s_incident_agent.notifications.repository import (
    DEFAULT_CLAIM_LEASE_SECONDS,
    NotificationRepository,
)
from k8s_incident_agent.notifications.service import NotificationService
from k8s_incident_agent.notifications.telegram import TelegramClient
from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.platform_kernel.events import EventEnvelope
from k8s_incident_agent.platform_kernel.metrics import (
    AIOPS_REGISTRY,
    aiops_notification_delivery_seconds,
    aiops_work_claim_total,
    aiops_work_complete_total,
    aiops_work_duration_seconds,
    aiops_work_queue_age_seconds,
    aiops_work_recovered_total,
    aiops_work_wake_total,
)
from k8s_incident_agent.platform_kernel.mongo import get_mongo_database, open_db
from k8s_incident_agent.platform_kernel.mongo_wake import MongoWakeListener, QueueWatch
from k8s_incident_agent.platform_kernel.observability import get_logger, redact_diagnostics
from k8s_incident_agent.platform_kernel.work_wake import WorkKind

logger = get_logger("k8s_incident_agent.notification_worker")


class NotificationWorker:
    def __init__(
        self,
        session_factory: Any = None,
        db: Optional[AsyncDatabase] = None,
        telegram_client: Optional[TelegramClient] = None,
        oncall_client: Optional[OnCallClient] = None,
        worker_id: Optional[str] = None,
        wake_listener: Optional[Any] = None,
        batch_size: Optional[int] = None,
        concurrency: Optional[int] = None,
        lease_seconds: Optional[int] = None,
        sweep_interval_seconds: Optional[float] = None,
        now_fn: Optional[Callable[[], datetime]] = None,
    ):
        self.session_factory = session_factory
        self.db = db
        if self.session_factory is None and self.db is None:
            self.db = get_mongo_database()
        self._now_fn = now_fn or (lambda: datetime.now(timezone.utc))
        self.consumer = NotificationConsumer(session_factory=self.session_factory, db=self.db)
        self.service = NotificationService(
            session_factory=self.session_factory,
            db=self.db,
            telegram_client=telegram_client,
            oncall_client=oncall_client,
            now_fn=self._now,
        )
        self.worker_id = worker_id or f"notif-worker-{uuid.uuid4().hex[:8]}"
        self.batch_size = (
            batch_size if batch_size is not None else settings.NOTIFICATION_WORKER_BATCH_SIZE
        )
        self.concurrency = (
            concurrency if concurrency is not None else settings.NOTIFICATION_WORKER_CONCURRENCY
        )
        self.lease_seconds = (
            lease_seconds if lease_seconds is not None else settings.NOTIFICATION_LEASE_SECONDS
        )
        self.sweep_interval_seconds = (
            sweep_interval_seconds
            if sweep_interval_seconds is not None
            else settings.WORK_SWEEP_INTERVAL_SECONDS
        )
        self._semaphore = asyncio.Semaphore(self.concurrency)
        self._claims_recovered = False
        self._stopping = False

        if wake_listener is not None:
            self.wake_listener = wake_listener
            self._owns_listener = False
        elif self.db is not None:
            self.wake_listener = MongoWakeListener(
                self.db,
                (QueueWatch("notification_attempts", WorkKind.NOTIFICATION),),
            )
            self._owns_listener = True
        else:
            self.wake_listener = None
            self._owns_listener = False

    @asynccontextmanager
    async def _get_context(self):
        if self.db is not None:
            yield self.db
        elif self.session_factory is not None:
            async with open_db(self.session_factory) as session:
                yield session
        else:
            raise RuntimeError("Neither db nor session_factory configured for NotificationWorker")

    def _now(self) -> datetime:
        now = self._now_fn()
        if now.tzinfo is None:
            return now.replace(tzinfo=timezone.utc)
        return now

    async def recover_expired_leases(self) -> int:
        now = self._now()
        async with self._get_context() as session:
            recovered = await NotificationRepository(session).recover_expired_leases(now)
        self._claims_recovered = True
        if recovered:
            aiops_work_recovered_total.labels(kind="notification").inc(recovered)
            logger.info(
                f"Worker {self.worker_id} recovered {recovered} expired notification leases",
                extra={
                    "work_id": "notif_lease_recovery",
                    "kind": "notification",
                    "claimed_by": self.worker_id,
                },
            )
        return recovered

    async def recover_stale_claims(
        self,
        lease_seconds: int = DEFAULT_CLAIM_LEASE_SECONDS,
    ) -> int:
        async with self._get_context() as session:
            recovered = await NotificationRepository(session).recover_stale_claims(lease_seconds)
        self._claims_recovered = True
        if recovered:
            aiops_work_recovered_total.labels(kind="notification").inc(recovered)
            logger.info(
                f"Requeued {recovered} stale notification claims",
                extra={
                    "work_id": "notif_stale_claim_recovery",
                    "kind": "notification",
                    "claimed_by": self.worker_id,
                },
            )
        return recovered

    async def _process_claimed_item(
        self, attempt: NotificationAttempt
    ) -> Optional[NotificationAttempt]:
        async with self._semaphore:
            stop_heartbeat = asyncio.Event()
            heartbeat_interval = max(0.1, self.lease_seconds / 3.0)

            async def _heartbeat():
                while not stop_heartbeat.is_set():
                    try:
                        await asyncio.wait_for(stop_heartbeat.wait(), timeout=heartbeat_interval)
                        break
                    except asyncio.TimeoutError:
                        now = self._now()
                        try:
                            async with self._get_context() as session:
                                renewed = await NotificationRepository(session).renew_lease(
                                    work_id=attempt.id,
                                    claim_token=attempt.claim_token,
                                    now=now,
                                    lease_seconds=self.lease_seconds,
                                )
                                if not renewed:
                                    logger.warning(
                                        f"Failed to renew lease for notification {attempt.id} "
                                        f"(token stale or attempt finished)",
                                        extra={
                                            "work_id": attempt.id,
                                            "run_id": attempt.run_id,
                                            "phase": attempt.phase.value.lower()
                                            if hasattr(attempt.phase, "value")
                                            else str(attempt.phase).lower(),
                                            "attempt": attempt.attempt,
                                            "claimed_by": self.worker_id,
                                        },
                                    )
                                    break
                        except Exception as ex:
                            logger.warning(
                                f"Error renewing lease for notification {attempt.id}: {redact_diagnostics(str(ex))}",
                                extra={
                                    "work_id": attempt.id,
                                    "run_id": attempt.run_id,
                                    "phase": attempt.phase.value.lower()
                                    if hasattr(attempt.phase, "value")
                                    else str(attempt.phase).lower(),
                                    "attempt": attempt.attempt,
                                    "claimed_by": self.worker_id,
                                },
                            )

            heartbeat_task = asyncio.create_task(_heartbeat())
            start_time = time.monotonic()
            channel = (
                attempt.channel.value.lower()
                if hasattr(attempt.channel, "value")
                else str(attempt.channel).lower()
            )
            phase = (
                attempt.phase.value.lower()
                if hasattr(attempt.phase, "value")
                else str(attempt.phase).lower()
            )
            result = "failed"
            try:
                logger.info(
                    f"Processing notification attempt {attempt.id}",
                    extra={
                        "work_id": attempt.id,
                        "run_id": attempt.run_id,
                        "phase": phase,
                        "attempt": attempt.attempt,
                        "claimed_by": self.worker_id,
                    },
                )
                res = await self.service.deliver_attempt(
                    attempt.id,
                    claim_token=attempt.claim_token,
                )
                if res is not None:
                    if res.state == NotificationState.SENT:
                        result = "sent"
                    elif res.state == NotificationState.RETRYING:
                        result = "retrying"
                    elif res.state == NotificationState.FAILED:
                        result = "failed"
                    elif res.state == NotificationState.SUPERSEDED:
                        result = "superseded"
                    else:
                        result = res.state.value.lower()
                else:
                    result = "stale"
                return res
            except Exception as ex:
                result = "failed"
                logger.exception(
                    f"Error processing notification attempt {attempt.id}: {redact_diagnostics(str(ex))}",
                    extra={
                        "work_id": attempt.id,
                        "run_id": attempt.run_id,
                        "phase": phase,
                        "attempt": attempt.attempt,
                        "claimed_by": self.worker_id,
                    },
                )
                raise
            finally:
                stop_heartbeat.set()
                heartbeat_task.cancel()
                with suppress(asyncio.CancelledError):
                    await heartbeat_task
                duration = time.monotonic() - start_time
                aiops_notification_delivery_seconds.labels(
                    channel=channel, phase=phase, result=result
                ).observe(duration)
                aiops_work_duration_seconds.labels(kind="notification", result=result).observe(duration)
                aiops_work_complete_total.labels(kind="notification", result=result).inc()

    async def drain_due(self) -> int:
        total_processed = 0
        while not self._stopping:
            now = self._now()
            async with self._get_context() as session:
                batch = await NotificationRepository(session).claim_due(
                    worker_id=self.worker_id,
                    now=now,
                    lease_seconds=self.lease_seconds,
                    limit=self.batch_size,
                )
            if not batch:
                aiops_work_claim_total.labels(kind="notification", result="empty").inc()
                break

            aiops_work_claim_total.labels(kind="notification", result="success").inc(len(batch))
            for item in batch:
                avail = item.available_at or item.created_at
                if avail:
                    if avail.tzinfo is None:
                        avail = avail.replace(tzinfo=timezone.utc)
                    age = max(0.0, (now - avail).total_seconds())
                    aiops_work_queue_age_seconds.labels(kind="notification").observe(age)

            tasks = [asyncio.create_task(self._process_claimed_item(item)) for item in batch]
            try:
                results = await asyncio.gather(*tasks, return_exceptions=True)
                for res in results:
                    if isinstance(res, Exception):
                        logger.exception(
                            f"Error processing notification attempt: {redact_diagnostics(str(res))}"
                        )
            except asyncio.CancelledError:
                for t in tasks:
                    t.cancel()
                with suppress(asyncio.CancelledError):
                    await asyncio.gather(*tasks, return_exceptions=True)
                raise

            total_processed += len(batch)
        return total_processed

    async def _wait_for_wake(self, timeout: float) -> set[WorkKind]:
        if self.wake_listener is None:
            await asyncio.sleep(timeout)
            aiops_work_wake_total.labels(result="timeout").inc()
            return set()

        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while not self._stopping:
            remaining = deadline - loop.time()
            if remaining <= 0:
                aiops_work_wake_total.labels(result="timeout").inc()
                return set()
            woken = await self.wake_listener.wait(timeout_seconds=remaining)
            if not woken:
                aiops_work_wake_total.labels(result="timeout").inc()
                return set()
            if len(woken) > 1:
                aiops_work_wake_total.labels(result="reconnect").inc()
                return woken
            if WorkKind.NOTIFICATION in woken:
                aiops_work_wake_total.labels(result="woken").inc()
                return woken
        return set()


    async def run_loop(self, poll_interval_seconds: Optional[float] = None) -> None:
        logger.info(f"Starting notification worker loop for {self.worker_id}")
        await self.recover_expired_leases()
        try:
            while not self._stopping:
                await self.drain_due()
                if self._stopping:
                    break

                now = self._now()
                async with self._get_context() as session:
                    next_due = await NotificationRepository(session).next_due_at()

                if next_due is not None:
                    delay = (next_due - now).total_seconds()
                    timeout = min(self.sweep_interval_seconds, max(0.0, delay))
                else:
                    timeout = self.sweep_interval_seconds

                await self._wait_for_wake(timeout)
        except asyncio.CancelledError:
            logger.info(f"Notification worker {self.worker_id} cancelled")
            raise
        finally:
            await self.close()

    async def close(self) -> None:
        self._stopping = True
        if self._owns_listener and self.wake_listener is not None:
            await self.wake_listener.close()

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
            await self.recover_expired_leases()

        now = self._now()
        async with self._get_context() as session:
            attempts = await NotificationRepository(session).claim_due(
                worker_id=self.worker_id,
                now=now,
                lease_seconds=self.lease_seconds,
                limit=1,
            )

        if not attempts:
            async with self._get_context() as session:
                attempt = await NotificationRepository(session).claim_next_pending(now=now)
            if attempt is None:
                aiops_work_claim_total.labels(kind="notification", result="empty").inc()
                return None
            aiops_work_claim_total.labels(kind="notification", result="success").inc()
            avail = attempt.available_at or attempt.created_at
            if avail:
                if avail.tzinfo is None:
                    avail = avail.replace(tzinfo=timezone.utc)
                age = max(0.0, (now - avail).total_seconds())
                aiops_work_queue_age_seconds.labels(kind="notification").observe(age)
            logger.info(
                f"Dispatching notification attempt {attempt.id}",
                extra={
                    "work_id": attempt.id,
                    "run_id": attempt.run_id,
                    "phase": attempt.phase.value.lower()
                    if hasattr(attempt.phase, "value")
                    else str(attempt.phase).lower(),
                    "attempt": attempt.attempt,
                    "claimed_by": self.worker_id,
                },
            )
            return await self._process_claimed_item(attempt)

        aiops_work_claim_total.labels(kind="notification", result="success").inc()
        attempt = attempts[0]
        avail = attempt.available_at or attempt.created_at
        if avail:
            if avail.tzinfo is None:
                avail = avail.replace(tzinfo=timezone.utc)
            age = max(0.0, (now - avail).total_seconds())
            aiops_work_queue_age_seconds.labels(kind="notification").observe(age)
        logger.info(
            f"Dispatching notification attempt {attempt.id}",
            extra={
                "work_id": attempt.id,
                "run_id": attempt.run_id,
                "phase": attempt.phase.value.lower()
                if hasattr(attempt.phase, "value")
                else str(attempt.phase).lower(),
                "attempt": attempt.attempt,
                "claimed_by": self.worker_id,
            },
        )
        return await self._process_claimed_item(attempt)


def start_metrics_server(port: int) -> None:
    """Start standalone Prometheus metrics server for notification worker."""
    try:
        prometheus_client.start_http_server(port, registry=AIOPS_REGISTRY)
        logger.info(f"Prometheus metrics server started on port {port}")
    except Exception as ex:
        logger.warning(f"Failed to start Prometheus metrics server on port {port}: {ex}")


async def main(db: Optional[AsyncDatabase] = None):
    start_metrics_server(settings.NOTIFICATION_METRICS_PORT)
    mongo_db = db if db is not None else get_mongo_database()
    worker = NotificationWorker(db=mongo_db)
    await worker.run_loop()


if __name__ == "__main__":
    asyncio.run(main())

