from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timezone
import time
from typing import Any, Optional
import uuid

import prometheus_client
from pymongo.asynchronous.database import AsyncDatabase

from k8s_incident_agent.alerts.events import AlertRaisedV1
from k8s_incident_agent.logformats.registry import registry_holder
from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.platform_kernel.events import EventEnvelope
from k8s_incident_agent.platform_kernel.mongo import close_mongo_client, get_mongo_database, open_db
from k8s_incident_agent.platform_kernel.mongo_wake import MongoWakeListener, QueueWatch
from k8s_incident_agent.platform_kernel.metrics import (
    AIOPS_REGISTRY,
    aiops_work_claim_total,
    aiops_work_complete_total,
    aiops_work_duration_seconds,
    aiops_work_queue_age_seconds,
    aiops_work_recovered_total,
    aiops_work_wake_total,
)
from k8s_incident_agent.platform_kernel.observability import get_logger, redact_diagnostics
from k8s_incident_agent.platform_kernel.work_wake import WorkKind
from k8s_incident_agent.rca.consumer import RcaConsumer
from k8s_incident_agent.rca.domain import RcaRun, RcaState
from k8s_incident_agent.rca.evidence import EvidenceCollector
from k8s_incident_agent.rca.providers import LiteLlmProvider, LlmProvider
from k8s_incident_agent.rca.repository import DEFAULT_CLAIM_LEASE_SECONDS, RcaRepository
from k8s_incident_agent.rca.service import RcaService
from k8s_incident_agent.platform_kernel.mongo import commit_unit

logger = get_logger("k8s_incident_agent.rca_worker")


class RcaWorker:
    def __init__(
        self,
        session_factory: Any = None,
        db: Optional[AsyncDatabase] = None,
        evidence_collector: Optional[EvidenceCollector] = None,
        llm_provider: Optional[LlmProvider] = None,
        worker_id: Optional[str] = None,
        wake_listener: Optional[Any] = None,
        batch_size: Optional[int] = None,
        concurrency: Optional[int] = None,
        lease_seconds: Optional[int] = None,
        sweep_interval_seconds: Optional[float] = None,
        now_fn: Optional[Callable[[], datetime]] = None,
        use_langgraph: Optional[bool] = None,
    ):
        self.db = db
        self.session_factory = session_factory
        if self.db is None and self.session_factory is None:
            self.db = get_mongo_database()
        self.consumer = RcaConsumer(session_factory=self.session_factory, db=self.db)
        self.service = RcaService(
            session_factory=self.session_factory,
            db=self.db,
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
            self.wake_listener = wake_listener
            self._owns_listener = False
        elif self.db is not None:
            self.wake_listener = MongoWakeListener(
                self.db,
                (QueueWatch("rca_runs", WorkKind.RCA),),
            )
            self._owns_listener = True
        else:
            self.wake_listener = None
            self._owns_listener = False

    @asynccontextmanager
    async def _as_session(self):
        target = self.db if self.db is not None else (
            self.session_factory if isinstance(self.session_factory, AsyncDatabase) else None
        )
        if target is not None:
            yield target
        elif self.session_factory is not None:
            async with open_db(self.session_factory) as session:
                yield session
        else:
            raise RuntimeError("RcaWorker requires db or session_factory")

    def _now(self) -> datetime:
        now = self._now_fn()
        if now.tzinfo is None:
            return now.replace(tzinfo=timezone.utc)
        return now

    async def recover_expired_leases(self) -> int:
        now = self._now()
        async with self._as_session() as session:
            recovered = await RcaRepository(session).recover_expired_leases(now)
            await commit_unit(session)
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

    async def recover_stale_claims(self, lease_seconds: int = 300) -> int:
        async with self._as_session() as session:
            recovered = await RcaRepository(session).recover_stale_claims(lease_seconds)
            await commit_unit(session)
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
                            async with self._as_session() as session:
                                renewed = await RcaRepository(session).renew_lease(
                                    work_id=run.id,
                                    claim_token=run.claim_token,
                                    now=now,
                                    lease_seconds=self.lease_seconds,
                                )
                                await commit_unit(session)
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
            try:
                processed_run = await self.service.analyze_run(run.id, claim_token=run.claim_token)
                duration = time.monotonic() - start_time
                if processed_run:
                    result = (
                        processed_run.state.value.lower()
                        if hasattr(processed_run.state, "value")
                        else str(processed_run.state).lower()
                    )
                else:
                    # analyze_run returns None when another worker's claim fenced this one out.
                    result = "fenced"
                aiops_work_duration_seconds.labels(kind="rca", result=result).observe(duration)
                aiops_work_complete_total.labels(kind="rca", result=result).inc()
                return processed_run
            except Exception as ex:
                duration = time.monotonic() - start_time
                aiops_work_duration_seconds.labels(kind="rca", result="failed").observe(duration)
                aiops_work_complete_total.labels(kind="rca", result="failed").inc()
                logger.error(
                    f"RCA execution failed for run {run.id}: {redact_diagnostics(str(ex))}",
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
                with suppress(asyncio.CancelledError):
                    await heartbeat_task

    async def claim_due_batch(self, limit: int) -> list[RcaRun]:
        now = self._now()
        async with self._as_session() as session:
            runs = await RcaRepository(session).claim_due_batch(
                worker_id=self.worker_id,
                now=now,
                lease_seconds=self.lease_seconds,
                limit=limit,
            )
            await commit_unit(session)
            if runs:
                aiops_work_claim_total.labels(kind="rca", result="success").inc(len(runs))
                for run in runs:
                    avail = run.available_at or run.started_at
                    if avail:
                        if avail.tzinfo is None:
                            avail = avail.replace(tzinfo=timezone.utc)
                        age = max(0.0, (now - avail).total_seconds())
                        aiops_work_queue_age_seconds.labels(kind="rca").observe(age)
            else:
                aiops_work_claim_total.labels(kind="rca", result="empty").inc()
        return runs

    async def drain_due(self) -> int:
        total_processed = 0
        while not self._stopping:
            batch = await self.claim_due_batch(limit=self.batch_size)
            if not batch:
                break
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
                async with self._as_session() as session:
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

        if isinstance(envelope.data, dict):
            alert_id = envelope.data.get("alert_id")
        else:
            alert_id = envelope.data.alert_id

        if not alert_id:
            return

        async with self._as_session() as session:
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
        async with self._as_session() as session:
            run = await RcaRepository(session).claim_next_run(
                worker_id=self.worker_id,
                now=now,
                lease_seconds=self.lease_seconds,
            )
            await commit_unit(session)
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
        return await self._process_claimed_item(run)

    async def process_queued_run(self, run_id: str | RcaRun) -> Optional[RcaRun]:
        if isinstance(run_id, RcaRun):
            run = run_id
            if run.state == RcaState.QUEUED:
                async with self._as_session() as session:
                    run = await RcaRepository(session).claim_queued_run(run.id)
                    await commit_unit(session)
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
            async with self._as_session() as session:
                run = await RcaRepository(session).claim_queued_run(run_id)
                await commit_unit(session)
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


async def main(db: Optional[AsyncDatabase] = None):
    start_metrics_server(settings.RCA_METRICS_PORT)
    mongo_db = db if db is not None else get_mongo_database()
    worker = RcaWorker(db=mongo_db)
    holder = registry_holder()
    if settings.LOG_PROFILE_WATCH_ENABLED:
        holder.start(mongo_db)
    try:
        await worker.run_loop()
    finally:
        await holder.stop()
        if db is None:
            await close_mongo_client()


if __name__ == "__main__":
    asyncio.run(main())
