import asyncio
from collections.abc import Callable
from contextlib import suppress
from datetime import datetime, timezone
import time
from typing import Optional
import uuid

import prometheus_client
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aiops_its.alerts.events import AlertRaisedV1
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.database import get_session_factory
from aiops_its.platform_kernel.events import EventEnvelope
from aiops_its.platform_kernel.metrics import (
    AIOPS_REGISTRY,
    aiops_work_claim_total,
    aiops_work_complete_total,
    aiops_work_duration_seconds,
    aiops_work_queue_age_seconds,
    aiops_work_recovered_total,
    aiops_work_wake_total,
)
from aiops_its.platform_kernel.observability import get_logger, redact_diagnostics
from aiops_its.platform_kernel.work_wake import (
    PostgresWakeListener,
    WorkKind,
    database_url_to_asyncpg_dsn,
)
from aiops_its.rca.consumer import RcaConsumer
from aiops_its.rca.domain import RcaRun, RcaState
from aiops_its.rca.evidence import EvidenceCollector
from aiops_its.rca.providers import LiteLlmProvider, LlmProvider
from aiops_its.rca.repository import DEFAULT_CLAIM_LEASE_SECONDS, RcaRepository
from aiops_its.rca.service import RcaService

logger = get_logger("aiops_its.rca_worker")


class RcaWorker:
    def __init__(
        self,
        session_factory: Optional[async_sessionmaker[AsyncSession]] = None,
        evidence_collector: Optional[EvidenceCollector] = None,
        llm_provider: Optional[LlmProvider] = None,
        worker_id: Optional[str] = None,
        wake_listener: Optional[PostgresWakeListener] = None,
        batch_size: Optional[int] = None,
        concurrency: Optional[int] = None,
        lease_seconds: Optional[int] = None,
        sweep_interval_seconds: Optional[float] = None,
        now_fn: Optional[Callable[[], datetime]] = None,
        use_langgraph: Optional[bool] = None,
    ):
        self.session_factory = session_factory or get_session_factory()
        self.consumer = RcaConsumer(session_factory=self.session_factory)
        self.service = RcaService(
            session_factory=self.session_factory,
            evidence_collector=evidence_collector,
            llm_provider=llm_provider,
            use_langgraph=use_langgraph,
        )
        self.worker_id = worker_id or f"rca-worker-{uuid.uuid4().hex[:8]}"
        self.batch_size = batch_size if batch_size is not None else settings.RCA_WORKER_BATCH_SIZE
        self.concurrency = concurrency if concurrency is not None else settings.RCA_WORKER_CONCURRENCY
        self.lease_seconds = lease_seconds if lease_seconds is not None else settings.RCA_LEASE_SECONDS
        self.sweep_interval_seconds = (
            sweep_interval_seconds
            if sweep_interval_seconds is not None
            else settings.WORK_SWEEP_INTERVAL_SECONDS
        )
        self._now_fn = now_fn or (lambda: datetime.now(timezone.utc))
        self._semaphore = asyncio.Semaphore(self.concurrency)
        self._claims_recovered = False
        self._stopping = False

        if wake_listener is not None:
            self.wake_listener: Optional[PostgresWakeListener] = wake_listener
            self._owns_listener = False
        else:
            dsn = database_url_to_asyncpg_dsn(settings.DATABASE_URL)
            if dsn.startswith("postgresql://"):
                self.wake_listener = PostgresWakeListener(dsn)
                self._owns_listener = True
            else:
                self.wake_listener = None
                self._owns_listener = False

    def _now(self) -> datetime:
        now = self._now_fn()
        if now.tzinfo is None:
            return now.replace(tzinfo=timezone.utc)
        return now

    async def recover_expired_leases(self) -> int:
        now = self._now()
        async with self.session_factory() as session:
            recovered = await RcaRepository(session).recover_expired_leases(now)
        self._claims_recovered = True
        if recovered:
            aiops_work_recovered_total.labels(kind="rca").inc(recovered)
            logger.info(
                f"Worker {self.worker_id} recovered {recovered} expired RCA leases",
                extra={
                    "work_id": "rca_lease_recovery",
                    "kind": "rca",
                    "claimed_by": self.worker_id,
                },
            )
        return recovered

    async def recover_stale_claims(
        self,
        lease_seconds: int = DEFAULT_CLAIM_LEASE_SECONDS,
    ) -> int:
        async with self.session_factory() as session:
            recovered = await RcaRepository(session).recover_stale_claims(lease_seconds)
        self._claims_recovered = True
        if recovered:
            aiops_work_recovered_total.labels(kind="rca").inc(recovered)
            logger.info(
                f"Requeued {recovered} stale RCA claims",
                extra={
                    "work_id": "rca_stale_claim_recovery",
                    "kind": "rca",
                    "claimed_by": self.worker_id,
                },
            )
        return recovered

    async def _process_claimed_item(self, run: RcaRun) -> Optional[RcaRun]:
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
                            async with self.session_factory() as session:
                                renewed = await RcaRepository(session).renew_lease(
                                    work_id=run.id,
                                    claim_token=run.claim_token,
                                    now=now,
                                    lease_seconds=self.lease_seconds,
                                )
                                if not renewed:
                                    logger.warning(
                                        f"Failed to renew lease for RCA run {run.id} "
                                        f"(fencing token stale or state modified)",
                                        extra={
                                            "work_id": run.id,
                                            "run_id": run.id,
                                            "attempt": run.attempt,
                                            "claimed_by": self.worker_id,
                                        },
                                    )
                                    break
                        except Exception as ex:
                            logger.warning(
                                f"Error renewing lease for RCA run {run.id}: {redact_diagnostics(str(ex))}",
                                extra={
                                    "work_id": run.id,
                                    "run_id": run.id,
                                    "attempt": run.attempt,
                                    "claimed_by": self.worker_id,
                                },
                            )

            heartbeat_task = asyncio.create_task(_heartbeat())
            start_time = time.monotonic()
            result = "failed"
            try:
                logger.info(
                    f"Starting RCA analysis for run {run.id}",
                    extra={
                        "work_id": run.id,
                        "run_id": run.id,
                        "attempt": run.attempt,
                        "claimed_by": self.worker_id,
                    },
                )
                res = await self.service.analyze_run(run.id, claim_token=run.claim_token)
                if res is not None:
                    if res.state in (RcaState.COMPLETED, RcaState.INSUFFICIENT_DATA):
                        result = "completed"
                    elif res.state == RcaState.FAILED:
                        result = "failed"
                    else:
                        result = res.state.value.lower()
                else:
                    result = "stale"
                return res
            except Exception as ex:
                result = "failed"
                logger.exception(
                    f"Error processing RCA run {run.id}: {redact_diagnostics(str(ex))}",
                    extra={
                        "work_id": run.id,
                        "run_id": run.id,
                        "attempt": run.attempt,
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
                aiops_work_duration_seconds.labels(kind="rca", result=result).observe(duration)
                aiops_work_complete_total.labels(kind="rca", result=result).inc()

    async def drain_due(self) -> int:
        total_processed = 0
        while not self._stopping:
            now = self._now()
            async with self.session_factory() as session:
                batch = await RcaRepository(session).claim_due(
                    worker_id=self.worker_id,
                    now=now,
                    lease_seconds=self.lease_seconds,
                    limit=self.batch_size,
                )
            if not batch:
                aiops_work_claim_total.labels(kind="rca", result="empty").inc()
                break

            aiops_work_claim_total.labels(kind="rca", result="success").inc(len(batch))
            for run in batch:
                avail = run.available_at or run.started_at
                if avail:
                    if avail.tzinfo is None:
                        avail = avail.replace(tzinfo=timezone.utc)
                    age = max(0.0, (now - avail).total_seconds())
                    aiops_work_queue_age_seconds.labels(kind="rca").observe(age)

            tasks = [asyncio.create_task(self._process_claimed_item(run)) for run in batch]
            try:
                results = await asyncio.gather(*tasks, return_exceptions=True)
                for res in results:
                    if isinstance(res, Exception):
                        logger.exception(
                            f"Error processing RCA run: {redact_diagnostics(str(res))}"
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
            if WorkKind.RCA in woken:
                aiops_work_wake_total.labels(result="woken").inc()
                return woken
        return set()


    async def run_loop(self, poll_interval_seconds: Optional[float] = None) -> None:
        logger.info(f"Starting RCA worker loop for {self.worker_id}")
        await self.recover_expired_leases()
        try:
            while not self._stopping:
                await self.drain_due()
                if self._stopping:
                    break

                now = self._now()
                async with self.session_factory() as session:
                    next_due = await RcaRepository(session).next_due_at()

                if next_due is not None:
                    delay = (next_due - now).total_seconds()
                    timeout = min(self.sweep_interval_seconds, max(0.0, delay))
                else:
                    timeout = self.sweep_interval_seconds

                await self._wait_for_wake(timeout)
        except asyncio.CancelledError:
            logger.info(f"RCA worker {self.worker_id} cancelled")
            raise
        finally:
            await self.close()

    async def close(self) -> None:
        self._stopping = True
        if self._owns_listener and self.wake_listener is not None:
            await self.wake_listener.close()

    async def process_alert_envelope(self, envelope: EventEnvelope[AlertRaisedV1] | EventEnvelope[dict]) -> None:
        """Compatibility adapter for historical outbox/inbox deliveries."""
        claimed = await self.consumer.handle_envelope(envelope)
        if not claimed:
            return

        # Extract alert_id
        if isinstance(envelope.data, dict):
            alert_id = envelope.data.get("alert_id")
        else:
            alert_id = envelope.data.alert_id

        if not alert_id:
            return

        async with self.session_factory() as session:
            rca_repo = RcaRepository(session)
            run = await rca_repo.get_latest_run_for_alert(alert_id)
            if not run:
                logger.error(f"Could not find run for alert {alert_id}")
                return
        await self.process_queued_run(run.id)

    async def process_next(self) -> Optional[RcaRun]:
        """Claim and process the oldest queued RCA run."""
        if not self._claims_recovered:
            await self.recover_expired_leases()

        now = self._now()
        async with self.session_factory() as session:
            runs = await RcaRepository(session).claim_due(
                worker_id=self.worker_id,
                now=now,
                lease_seconds=self.lease_seconds,
                limit=1,
            )

        if not runs:
            async with self.session_factory() as session:
                run = await RcaRepository(session).claim_next_queued()
            if run is None:
                aiops_work_claim_total.labels(kind="rca", result="empty").inc()
                return None
            aiops_work_claim_total.labels(kind="rca", result="success").inc()
            avail = run.available_at or run.started_at
            if avail:
                if avail.tzinfo is None:
                    avail = avail.replace(tzinfo=timezone.utc)
                age = max(0.0, (now - avail).total_seconds())
                aiops_work_queue_age_seconds.labels(kind="rca").observe(age)
            return await self.process_queued_run(run)

        aiops_work_claim_total.labels(kind="rca", result="success").inc()
        run = runs[0]
        avail = run.available_at or run.started_at
        if avail:
            if avail.tzinfo is None:
                avail = avail.replace(tzinfo=timezone.utc)
            age = max(0.0, (now - avail).total_seconds())
            aiops_work_queue_age_seconds.labels(kind="rca").observe(age)
        return await self._process_claimed_item(run)

    async def process_queued_run(self, run_id: str | RcaRun) -> Optional[RcaRun]:
        """Claim and process one specific queued run.

        A run object returned by a claim is accepted as well, which keeps this
        method useful for callers that separate claiming from processing.
        """
        if isinstance(run_id, RcaRun):
            run = run_id
            if run.state == RcaState.QUEUED:
                async with self.session_factory() as session:
                    run = await RcaRepository(session).claim_queued_run(run.id)
                    if run:
                        aiops_work_claim_total.labels(kind="rca", result="success").inc()
                        now = self._now()
                        avail = run.available_at or run.started_at
                        if avail:
                            if avail.tzinfo is None:
                                avail = avail.replace(tzinfo=timezone.utc)
                            age = max(0.0, (now - avail).total_seconds())
                            aiops_work_queue_age_seconds.labels(kind="rca").observe(age)
                    else:
                        aiops_work_claim_total.labels(kind="rca", result="empty").inc()
        else:
            async with self.session_factory() as session:
                run = await RcaRepository(session).claim_queued_run(run_id)
                if run:
                    aiops_work_claim_total.labels(kind="rca", result="success").inc()
                    now = self._now()
                    avail = run.available_at or run.started_at
                    if avail:
                        if avail.tzinfo is None:
                            avail = avail.replace(tzinfo=timezone.utc)
                        age = max(0.0, (now - avail).total_seconds())
                        aiops_work_queue_age_seconds.labels(kind="rca").observe(age)
                else:
                    aiops_work_claim_total.labels(kind="rca", result="empty").inc()

        if run is None:
            return None

        logger.info(
            f"Starting RCA analysis for run {run.id}",
            extra={
                "work_id": run.id,
                "run_id": run.id,
                "attempt": run.attempt,
                "claimed_by": self.worker_id,
            },
        )
        return await self._process_claimed_item(run)


def start_metrics_server(port: int) -> None:
    """Start standalone Prometheus metrics server for RCA worker."""
    try:
        prometheus_client.start_http_server(port, registry=AIOPS_REGISTRY)
        logger.info(f"Prometheus metrics server started on port {port}")
    except Exception as ex:
        logger.warning(f"Failed to start Prometheus metrics server on port {port}: {ex}")


async def main():
    start_metrics_server(settings.RCA_METRICS_PORT)
    worker = RcaWorker()
    await worker.run_loop()


if __name__ == "__main__":
    asyncio.run(main())

