import asyncio
from datetime import datetime, timedelta, timezone
import time
from typing import Optional
import uuid

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from aiops_its.alerts.domain import AlertRecord
from aiops_its.alerts.persistence import AlertRecordModel
from aiops_its.alerts.repository import AlertRepository
from aiops_its.alerts.service import AlertService
from aiops_its.apps.notification_worker import NotificationWorker
from aiops_its.apps.rca_worker import RcaWorker
from aiops_its.notifications.domain import (
    NotificationAttempt,
    NotificationChannel,
    NotificationPhase,
    NotificationState,
)
from aiops_its.notifications.persistence import NotificationAttemptModel
from aiops_its.notifications.repository import NotificationRepository
from aiops_its.notifications.telegram import TelegramDeliveryReceipt
from aiops_its.platform_kernel.database import Base
from aiops_its.platform_kernel.work_wake import WorkKind
from aiops_its.rca.domain import RcaReport, RcaRun, RcaState
from aiops_its.rca.evidence import EvidenceBundle, EvidenceItem
from aiops_its.rca.persistence import RcaRunModel
from aiops_its.rca.repository import RcaRepository
from aiops_its.rca.schemas import RcaAnalysisResult, RootCause


# =========================================================================
# Test Doubles and Helpers
# =========================================================================

class ControlledWakeListener:
    """Mock wake listener that can drop notifications or simulate reconnects."""

    def __init__(self):
        self.queue: asyncio.Queue[set[WorkKind]] = asyncio.Queue()
        self.closed = False
        self.drop_notifications = False
        self.wait_calls = 0

    async def wait(self, timeout_seconds: float) -> set[WorkKind]:
        self.wait_calls += 1
        try:
            return await asyncio.wait_for(self.queue.get(), timeout=timeout_seconds)
        except asyncio.TimeoutError:
            return set()

    def notify(self, *kinds: WorkKind) -> None:
        if not self.drop_notifications:
            self.queue.put_nowait(set(kinds))

    def simulate_reconnect(self) -> None:
        """Simulate reconnect by returning both work kinds as PostgresWakeListener does."""
        self.queue.put_nowait({WorkKind.RCA, WorkKind.NOTIFICATION})

    async def close(self) -> None:
        self.closed = True


class ConcurrencyTrackingEvidenceCollector:
    def __init__(self, delay: float = 0.02):
        self.delay = delay
        self.active_concurrency = 0
        self.max_concurrency = 0
        self.call_count = 0

    async def collect(self, alert):
        self.active_concurrency += 1
        self.call_count += 1
        self.max_concurrency = max(self.max_concurrency, self.active_concurrency)
        try:
            if self.delay > 0:
                await asyncio.sleep(self.delay)
            return EvidenceBundle(
                alert_id=alert.id,
                window={},
                items=[
                    EvidenceItem(
                        id=f"ev-{alert.id}",
                        type="METRIC",
                        query_template_id="http_requests_5xx_rate",
                        parameters={"service": alert.service},
                        time_range={},
                        checksum="chk-storm",
                        redacted_excerpt="5xx error rate high",
                    )
                ],
                unavailable_sources=[],
            )
        finally:
            self.active_concurrency -= 1


class ConcurrencyTrackingLlmProvider:
    def __init__(self, delay: float = 0.02):
        self.delay = delay
        self.active_concurrency = 0
        self.max_concurrency = 0
        self.call_count = 0

    async def analyze(self, alert, bundle, feedback=None, **kwargs) -> RcaAnalysisResult:
        self.active_concurrency += 1
        self.call_count += 1
        self.max_concurrency = max(self.max_concurrency, self.active_concurrency)
        try:
            if self.delay > 0:
                await asyncio.sleep(self.delay)
            return RcaAnalysisResult(
                summary="Storm incident root cause identified",
                root_causes=[
                    RootCause(
                        rank=1,
                        title="Service Overload",
                        explanation="Connection pool exhausted during traffic burst",
                        confidence=0.92,
                        evidence_ids=[f"ev-{alert.id}"],
                    )
                ],
                suggested_actions=[],
                missing_data=[],
                overall_confidence=0.92,
            )
        finally:
            self.active_concurrency -= 1


class ConcurrencyTrackingTelegramClient:
    def __init__(self, delay: float = 0.01):
        self.delay = delay
        self.active_concurrency = 0
        self.max_concurrency = 0
        self.deliveries: list[dict] = []
        self.edits: list[dict] = []

    async def send_message(self, chat_id: str, text: str) -> TelegramDeliveryReceipt:
        self.active_concurrency += 1
        self.max_concurrency = max(self.max_concurrency, self.active_concurrency)
        try:
            if self.delay > 0:
                await asyncio.sleep(self.delay)
            msg_id = f"tg-storm-{len(self.deliveries) + 1}"
            self.deliveries.append({"chat_id": chat_id, "text": text, "id": msg_id})
            return TelegramDeliveryReceipt(message_id=msg_id, status="SENT", error=None)
        finally:
            self.active_concurrency -= 1

    async def edit_message(self, chat_id: str, message_id: str, text: str) -> TelegramDeliveryReceipt:
        self.active_concurrency += 1
        self.max_concurrency = max(self.max_concurrency, self.active_concurrency)
        try:
            if self.delay > 0:
                await asyncio.sleep(self.delay)
            self.edits.append({"chat_id": chat_id, "message_id": message_id, "text": text})
            return TelegramDeliveryReceipt(message_id=str(message_id), status="SENT", error=None)
        finally:
            self.active_concurrency -= 1


@pytest.fixture
async def storm_session_factory(tmp_path):
    db_path = tmp_path / f"storm_test_{uuid.uuid4().hex}.db"
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{db_path}",
        connect_args={"timeout": 30},
        echo=False,
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    yield factory

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


# =========================================================================
# Step 1: 100-Webhook Storm Test
# =========================================================================

@pytest.mark.asyncio
async def test_100_webhook_storm_deduplication_and_coalescing(storm_session_factory):
    """
    Step 1: 100-webhook storm test.
    Simulate 100 webhook requests for the same fingerprint arriving rapidly/concurrently.
    Assert:
    - Exactly 1 alert record is created.
    - Exactly 1 RCA run is queued for this lifecycle.
    - Does NOT produce 100 Telegram messages (phase coalescing / dedup).
    - Provider calls are strictly bounded by configured concurrency limits.
    """
    fingerprint = "fp-storm-100"
    base_payload = {
        "receiver": "aiops-webhook",
        "status": "firing",
        "alerts": [
            {
                "status": "firing",
                "labels": {
                    "alertname": "HighErrorRate",
                    "service": "checkout-service",
                    "environment": "production",
                    "severity": "critical",
                    "fingerprint": fingerprint,
                },
                "annotations": {
                    "summary": "Checkout service error rate elevated",
                    "description": "5xx error rate exceeded 5% threshold",
                },
                "startsAt": "2026-09-14T00:00:00Z",
            }
        ],
    }

    # Simulate 100 incoming webhook requests
    total_requests = 100
    batch_size = 10
    ingestion_results = []

    for i in range(0, total_requests, batch_size):
        async def send_single():
            async with storm_session_factory() as session:
                service = AlertService(session)
                return await service.ingest_alertmanager_payload(base_payload)

        batch_results = await asyncio.gather(*[send_single() for _ in range(batch_size)])
        ingestion_results.extend(batch_results)

    total_accepted = sum(r.accepted for r in ingestion_results)
    total_duplicate = sum(r.duplicate for r in ingestion_results)
    assert total_accepted == 1, f"Expected exactly 1 accepted alert, got {total_accepted}"
    assert total_duplicate == 99, f"Expected 99 deduplicated heartbeats, got {total_duplicate}"

    # Verify DB state: exactly 1 alert, 1 RCA run, 1 initial notification attempt
    async with storm_session_factory() as session:
        alerts_count = (await session.execute(select(func.count(AlertRecordModel.id)))).scalar_one()
        runs_count = (await session.execute(select(func.count(RcaRunModel.id)))).scalar_one()
        notifs_count = (await session.execute(select(func.count(NotificationAttemptModel.id)))).scalar_one()

        assert alerts_count == 1
        assert runs_count == 1
        assert notifs_count == 1

        initial_attempt = (await session.execute(select(NotificationAttemptModel))).scalar_one()
        assert initial_attempt.phase == "INITIAL"
        assert initial_attempt.state == "PENDING"

    # Setup workers with strict concurrency limits
    collector = ConcurrencyTrackingEvidenceCollector(delay=0.02)
    llm_provider = ConcurrencyTrackingLlmProvider(delay=0.02)
    telegram_client = ConcurrencyTrackingTelegramClient(delay=0.01)

    rca_concurrency = 2
    notif_concurrency = 4

    rca_worker = RcaWorker(
        session_factory=storm_session_factory,
        evidence_collector=collector,
        llm_provider=llm_provider,
        concurrency=rca_concurrency,
        use_langgraph=False,
    )
    notif_worker = NotificationWorker(
        session_factory=storm_session_factory,
        telegram_client=telegram_client,
        concurrency=notif_concurrency,
    )

    # 1. Notification worker drains initial attempt -> 1 Telegram message
    notif_drain_1 = await notif_worker.drain_due()
    assert notif_drain_1 == 1
    assert len(telegram_client.deliveries) == 1
    assert len(telegram_client.edits) == 0
    assert "FIRING — HighErrorRate" in telegram_client.deliveries[0]["text"]
    assert "RCA in progress" in telegram_client.deliveries[0]["text"]

    # 2. RCA worker drains queued run -> 1 RCA run completed, enqueues ENRICHMENT
    rca_drain = await rca_worker.drain_due()
    assert rca_drain == 1
    assert collector.call_count == 1
    assert llm_provider.call_count == 1
    assert collector.max_concurrency <= rca_concurrency
    assert llm_provider.max_concurrency <= rca_concurrency

    # 3. Notification worker drains enrichment attempt -> 1 Telegram edit
    notif_drain_2 = await notif_worker.drain_due()
    assert notif_drain_2 == 1
    assert len(telegram_client.deliveries) == 1  # Still only 1 message sent
    assert len(telegram_client.edits) == 1       # Edited existing message
    assert "Storm incident root cause identified" in telegram_client.edits[0]["text"]

    # Assert bounded concurrency across workers
    assert telegram_client.max_concurrency <= notif_concurrency


# =========================================================================
# Step 2: Lost-Wake Test
# =========================================================================

@pytest.mark.asyncio
async def test_lost_wake_safety_sweep_recovers_and_completes_work(storm_session_factory):
    """
    Step 2: Lost-wake test.
    Intentionally suppress NOTIFY (wake signal lost / dropped).
    Advance sweep clock and prove worker safely sweeps and completes queued work.
    """
    listener = ControlledWakeListener()
    listener.drop_notifications = True  # Drop all wake hints

    collector = ConcurrencyTrackingEvidenceCollector()
    llm_provider = ConcurrencyTrackingLlmProvider()

    # Short sweep interval (0.05s) to test safety sweep quickly without real 30s delay
    worker = RcaWorker(
        session_factory=storm_session_factory,
        evidence_collector=collector,
        llm_provider=llm_provider,
        wake_listener=listener,
        sweep_interval_seconds=0.05,
        use_langgraph=False,
    )

    # Worker starts running in background
    worker_task = asyncio.create_task(worker.run_loop())

    try:
        # Wait until worker finishes initial startup sweep and enters wait()
        while listener.wait_calls == 0:
            await asyncio.sleep(0.01)

        # Ingest work directly into DB while wake signal is suppressed
        now = datetime.now(timezone.utc) - timedelta(seconds=1)
        async with storm_session_factory() as session:
            alert = AlertRecord.raise_alert(
                fingerprint="fp-lost-wake-storm",
                alert_name="DatabaseHighCpu",
                service="db-service",
                environment="production",
                severity="critical",
                starts_at=now,
            )
            await AlertRepository(session).save(alert)
            run = RcaRun.create(alert_id=alert.id)
            run.available_at = now
            await RcaRepository(session).save_run(run)
            await session.commit()
            run_id = run.id

        # Wake signal is dropped, so worker will not receive any NOTIFY
        assert listener.queue.empty()

        # Safety sweep must pick up the work and complete it
        async def wait_for_sweep_completion():
            while True:
                async with storm_session_factory() as session:
                    r = await RcaRepository(session).get_run_by_id(run_id)
                    if r and r.state == RcaState.COMPLETED:
                        return r
                await asyncio.sleep(0.02)

        completed_run = await asyncio.wait_for(wait_for_sweep_completion(), timeout=5.0)
        assert completed_run is not None
        assert completed_run.state == RcaState.COMPLETED
        assert collector.call_count == 1
    finally:
        worker_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await worker_task
        await worker.close()


# =========================================================================
# Step 3: Listener Disconnect/Reconnect Test
# =========================================================================

@pytest.mark.asyncio
async def test_listener_disconnect_reconnect_triggers_immediate_rescan(storm_session_factory):
    """
    Step 3: Listener disconnect/reconnect test.
    Simulate listener disconnect followed by reconnect returning both work kinds.
    Prove worker immediately performs full rescan of all durable queues without waiting for sweep.
    """
    listener = ControlledWakeListener()

    collector = ConcurrencyTrackingEvidenceCollector()
    llm_provider = ConcurrencyTrackingLlmProvider()

    # Set a long sweep interval (30.0s) so that the only reason work completes quickly
    # is the reconnect event triggering an immediate full rescan.
    worker = RcaWorker(
        session_factory=storm_session_factory,
        evidence_collector=collector,
        llm_provider=llm_provider,
        wake_listener=listener,
        sweep_interval_seconds=30.0,
        use_langgraph=False,
    )

    worker_task = asyncio.create_task(worker.run_loop())

    try:
        # Wait for worker to enter wait()
        while listener.wait_calls == 0:
            await asyncio.sleep(0.01)

        # Enqueue work during simulated disconnect
        now = datetime.now(timezone.utc) - timedelta(seconds=1)
        async with storm_session_factory() as session:
            alert = AlertRecord.raise_alert(
                fingerprint="fp-reconnect-storm",
                alert_name="MemoryExhaustion",
                service="cache-service",
                environment="production",
                severity="critical",
                starts_at=now,
            )
            await AlertRepository(session).save(alert)
            run = RcaRun.create(alert_id=alert.id)
            run.available_at = now
            await RcaRepository(session).save_run(run)
            await session.commit()
            run_id = run.id

        # Worker is currently blocked on wait() with 30s timeout.
        # Now simulate reconnect returning both work kinds.
        start_time = time.monotonic()
        listener.simulate_reconnect()

        # The worker should wake up IMMEDIATELY (well under 2s, far before the 30s sweep)
        async def wait_for_reconnect_drain():
            while True:
                async with storm_session_factory() as session:
                    r = await RcaRepository(session).get_run_by_id(run_id)
                    if r and r.state == RcaState.COMPLETED:
                        return r
                await asyncio.sleep(0.02)

        completed_run = await asyncio.wait_for(wait_for_reconnect_drain(), timeout=5.0)
        elapsed = time.monotonic() - start_time
        assert completed_run.state == RcaState.COMPLETED
        assert elapsed < 2.0, f"Expected immediate wake after reconnect (<2.0s), took {elapsed}s"
    finally:
        worker_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await worker_task
        await worker.close()


# =========================================================================
# Step 4: Crash/Reclaim Test with Token Fencing
# =========================================================================

@pytest.mark.asyncio
async def test_worker_crash_reclaim_and_token_fencing(storm_session_factory):
    """
    Step 4: Crash/reclaim test.
    Worker 1 claims run with token A, then crashes/stops.
    Lease expires. Worker 2 recovers expired lease, claims with token B, and completes.
    Prove that if Worker 1 subsequently attempts completion with token A, it is fenced out (0 rows updated).
    """
    now = datetime.now(timezone.utc)
    alert_id = f"alert-crash-{uuid.uuid4().hex[:8]}"

    # Setup alert and queued run
    async with storm_session_factory() as session:
        alert = AlertRecord.raise_alert(
            fingerprint="fp-crash-reclaim",
            alert_name="DiskFull",
            service="storage-service",
            environment="production",
            severity="critical",
            starts_at=now,
        )
        alert.id = alert_id
        await AlertRepository(session).save(alert)
        run = RcaRun.create(alert_id=alert_id)
        run.available_at = now - timedelta(seconds=10)
        await RcaRepository(session).save_run(run)
        await session.commit()
        run_id = run.id

    # 1. Worker 1 claims run with lease of 5 seconds
    async with storm_session_factory() as session:
        rca_repo = RcaRepository(session)
        claimed_w1 = await rca_repo.claim_due(
            worker_id="worker-crash-1",
            now=now,
            lease_seconds=5,
            limit=1,
        )
        assert len(claimed_w1) == 1
        item_w1 = claimed_w1[0]
        token_a = item_w1.claim_token
        assert token_a is not None
        assert item_w1.claimed_by == "worker-crash-1"
        assert item_w1.state == RcaState.COLLECTING_CONTEXT

    # Worker 1 "crashes" (does no work, does not renew lease, does not commit completion)

    # 2. Time advances past lease expiry (6 seconds later)
    reclaim_time = now + timedelta(seconds=6)

    # Worker 2 recovers expired leases
    async with storm_session_factory() as session:
        rca_repo = RcaRepository(session)
        recovered_count = await rca_repo.recover_expired_leases(reclaim_time)
        assert recovered_count == 1
        await session.commit()

    # 3. Worker 2 claims due work and receives token B
    async with storm_session_factory() as session:
        rca_repo = RcaRepository(session)
        claimed_w2 = await rca_repo.claim_due(
            worker_id="worker-reclaim-2",
            now=reclaim_time,
            lease_seconds=300,
            limit=1,
        )
        assert len(claimed_w2) == 1
        item_w2 = claimed_w2[0]
        token_b = item_w2.claim_token
        assert token_b is not None
        assert token_b != token_a
        assert item_w2.claimed_by == "worker-reclaim-2"

        # Worker 2 completes work successfully with token B
        w2_completed = await rca_repo.complete_run_fenced(
            run_id=run_id,
            claim_token=token_b,
            state=RcaState.COMPLETED,
            now=reclaim_time + timedelta(seconds=1),
            summary="Worker 2 completed analysis successfully",
        )
        assert w2_completed is True
        await session.commit()

    # 4. Worker 1 "wakes up from crash/zombie state" and tries to complete with stale token A
    async with storm_session_factory() as session:
        rca_repo = RcaRepository(session)

        # Stale token A completion MUST return False (0 rows updated / fenced out)
        stale_completion = await rca_repo.complete_run_fenced(
            run_id=run_id,
            claim_token=token_a,
            state=RcaState.COMPLETED,
            now=reclaim_time + timedelta(seconds=10),
            summary="Stale Worker 1 attempting overwrite",
        )
        assert stale_completion is False, "Worker 1 with stale token A must be fenced out"

        # Also test stale token A transition to ANALYZING must fail
        stale_transition = await rca_repo.transition_analyzing_fenced(
            run_id=run_id,
            claim_token=token_a,
            now=reclaim_time + timedelta(seconds=10),
        )
        assert stale_transition is False, "Stale transition with token A must be rejected"

        # Verify DB preserves Worker 2's completion
        final_run = await rca_repo.get_run_by_id(run_id)
        assert final_run.state == RcaState.COMPLETED
        assert final_run.claim_token is None
        assert final_run.lease_expires_at is None
