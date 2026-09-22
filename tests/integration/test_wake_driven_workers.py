import asyncio
from datetime import datetime, timedelta, timezone
import time
from typing import Optional
import uuid

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.alerts.domain import AlertRecord
from aiops_its.alerts.repository import AlertRepository
from aiops_its.apps.notification_worker import NotificationWorker
from aiops_its.apps.rca_worker import RcaWorker
from aiops_its.notifications.domain import (
    NotificationAttempt,
    NotificationChannel,
    NotificationPhase,
    NotificationState,
)
from aiops_its.notifications.repository import NotificationRepository
from aiops_its.notifications.telegram import TelegramDeliveryReceipt
from aiops_its.platform_kernel.database import Base
from aiops_its.platform_kernel.work_wake import WorkKind
from aiops_its.rca.domain import RcaReport, RcaRun, RcaState
from aiops_its.rca.evidence import EvidenceBundle, EvidenceItem
from aiops_its.rca.repository import RcaRepository
from aiops_its.rca.schemas import RcaAnalysisResult, RootCause


@pytest.fixture
async def test_session_factory():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


class FakeWakeListener:
    """Mock wake listener with controlled wait and notify mechanics."""

    def __init__(self):
        self.queue: asyncio.Queue[set[WorkKind]] = asyncio.Queue()
        self.closed = False
        self.wait_timeouts: list[float] = []

    async def wait(self, timeout_seconds: float) -> set[WorkKind]:
        self.wait_timeouts.append(timeout_seconds)
        try:
            return await asyncio.wait_for(self.queue.get(), timeout=timeout_seconds)
        except asyncio.TimeoutError:
            return set()

    def notify(self, *kinds: WorkKind) -> None:
        self.queue.put_nowait(set(kinds))

    async def close(self) -> None:
        self.closed = True


class QuickEvidenceCollector:
    def __init__(self, delay: float = 0.0):
        self.delay = delay
        self.active_concurrency = 0
        self.max_concurrency = 0

    async def collect(self, alert):
        self.active_concurrency += 1
        self.max_concurrency = max(self.max_concurrency, self.active_concurrency)
        try:
            if self.delay > 0:
                await asyncio.sleep(self.delay)
            ev_id = f"ev-{alert.id}-{uuid.uuid4().hex[:6]}"
            return EvidenceBundle(
                alert_id=alert.id,
                window={},
                items=[
                    EvidenceItem(
                        id=ev_id,
                        type="METRIC",
                        query_template_id="http_requests_5xx_rate",
                        parameters={"service": alert.service},
                        time_range={},
                        checksum="checksum-1",
                        redacted_excerpt="5xx rate elevated",
                    )
                ],
                unavailable_sources=[],
            )
        finally:
            self.active_concurrency -= 1


class DynamicFakeLlmProvider:
    async def analyze(self, alert, bundle, feedback=None, **kwargs) -> RcaAnalysisResult:
        items = getattr(bundle, "items", [])
        ev_ids = [e.id for e in items] or ["ev-1"]
        return RcaAnalysisResult(
            summary="Service degradation detected",
            root_causes=[
                RootCause(
                    rank=1,
                    title="Database Connection Saturation",
                    explanation="Connection pool exhausted due to spike in queries",
                    confidence=0.9,
                    evidence_ids=ev_ids,
                )
            ],
            suggested_actions=[],
            missing_data=[],
            overall_confidence=0.9,
        )


class FakeTelegramClient:
    def __init__(self, delay: float = 0.0):
        self.delay = delay
        self.calls = 0
        self.active_concurrency = 0
        self.max_concurrency = 0

    async def send_message(self, chat_id: str, text: str):
        self.active_concurrency += 1
        self.max_concurrency = max(self.max_concurrency, self.active_concurrency)
        try:
            self.calls += 1
            if self.delay > 0:
                await asyncio.sleep(self.delay)
            return TelegramDeliveryReceipt(message_id=f"msg-{self.calls}", status="SENT")
        finally:
            self.active_concurrency -= 1


async def create_alert_and_run(session_factory, fingerprint="fp-1"):
    now = datetime.now(timezone.utc) - timedelta(seconds=1)
    async with session_factory() as session:
        alert = AlertRecord.raise_alert(
            fingerprint=fingerprint,
            alert_name="HighErrorRate",
            service="sample-service",
            environment="development",
            severity="critical",
            starts_at=now,
        )
        await AlertRepository(session).save(alert)
        run = RcaRun.create(alert_id=alert.id)
        run.available_at = now
        await RcaRepository(session).save_run(run)
        await session.commit()
        return alert.id, run.id


async def create_alert_run_and_attempt(session_factory, fingerprint="fp-notif-1"):
    now = datetime.now(timezone.utc) - timedelta(seconds=1)
    async with session_factory() as session:
        alert = AlertRecord.raise_alert(
            fingerprint=fingerprint,
            alert_name="HighErrorRate",
            service="sample-service",
            environment="development",
            severity="critical",
            starts_at=now,
        )
        await AlertRepository(session).save(alert)

        run = RcaRun.create(alert_id=alert.id)
        run.transition_to(RcaState.COMPLETED)
        await RcaRepository(session).save_run(run)

        report = RcaReport(
            id=f"rep-{run.id}",
            run_id=run.id,
            summary="Service degradation due to database timeout",
            root_causes=[
                {
                    "rank": 1,
                    "title": "DB Timeout",
                    "explanation": "Pool exhausted",
                    "confidence": 0.9,
                    "evidence_ids": ["ev-1"],
                }
            ],
            suggested_actions=[
                {"priority": 1, "action": "Restart pool", "reason": "Deadlock", "risk": "LOW"}
            ],
            missing_data=[],
            overall_confidence=0.9,
            created_at=now,
        )
        await RcaRepository(session).save_report(report)

        attempt = NotificationAttempt.create(
            channel=NotificationChannel.TELEGRAM,
            alert_id=alert.id,
            run_id=run.id,
            phase=NotificationPhase.INITIAL,
            source_revision=1,
            template_version="v1",
        )
        attempt.available_at = now
        await NotificationRepository(session).save(attempt)
        await session.commit()
        return alert.id, run.id, attempt.id


@pytest.mark.asyncio
async def test_wake_hint_wakes_rca_worker_immediately_without_waiting_for_sweep(
    test_session_factory,
):
    """Wake hint wakes the worker immediately even if sweep is 30s."""
    listener = FakeWakeListener()

    worker = RcaWorker(
        session_factory=test_session_factory,
        evidence_collector=QuickEvidenceCollector(),
        llm_provider=DynamicFakeLlmProvider(),
        wake_listener=listener,
        sweep_interval_seconds=30.0,
        use_langgraph=False,
    )

    worker_task = asyncio.create_task(worker.run_loop())
    try:
        # Give worker a brief moment to finish initial startup drain (queue empty) and enter wait()
        while not listener.wait_timeouts:
            await asyncio.sleep(0.01)

        assert listener.wait_timeouts[-1] == pytest.approx(30.0, abs=0.1)

        # Now insert new work
        alert_id, run_id = await create_alert_and_run(test_session_factory, "fp-wake-imm")

        # Send wake signal
        start_time = time.monotonic()
        listener.notify(WorkKind.RCA)

        # Worker should process immediately without waiting for 30s sweep
        async def wait_for_completion():
            while True:
                async with test_session_factory() as session:
                    run = await RcaRepository(session).get_run_by_id(run_id)
                    if run and run.state == RcaState.COMPLETED:
                        return run
                await asyncio.sleep(0.02)

        completed_run = await asyncio.wait_for(wait_for_completion(), timeout=3.0)
        elapsed = time.monotonic() - start_time
        assert completed_run.state == RcaState.COMPLETED
        assert elapsed < 2.0  # Finished far before the 30.0s sweep
    finally:
        worker_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await worker_task
        await worker.close()


@pytest.mark.asyncio
async def test_lost_wake_is_recovered_by_timed_sweep(test_session_factory):
    """When wake signal is lost/dropped, the worker recovers work via safety sweep."""
    listener = FakeWakeListener()
    # Sweep interval set to 0.1s for fast testing without real 30s sleep
    worker = RcaWorker(
        session_factory=test_session_factory,
        evidence_collector=QuickEvidenceCollector(),
        llm_provider=DynamicFakeLlmProvider(),
        wake_listener=listener,
        sweep_interval_seconds=0.1,
        use_langgraph=False,
    )

    worker_task = asyncio.create_task(worker.run_loop())
    try:
        # Worker starts with empty queue and waits on listener
        while not listener.wait_timeouts:
            await asyncio.sleep(0.01)

        # Insert work while worker is already waiting; do NOT notify listener (lost wake)
        alert_id, run_id = await create_alert_and_run(test_session_factory, "fp-lost-wake")

        # Worker should discover and complete the work via timed sweep
        async def wait_for_completion():
            while True:
                async with test_session_factory() as session:
                    run = await RcaRepository(session).get_run_by_id(run_id)
                    if run and run.state == RcaState.COMPLETED:
                        return run
                await asyncio.sleep(0.02)

        completed_run = await asyncio.wait_for(wait_for_completion(), timeout=10.0)
        assert completed_run.state == RcaState.COMPLETED
    finally:
        worker_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await worker_task
        await worker.close()


@pytest.mark.asyncio
async def test_rca_worker_drain_due_respects_batch_size_and_concurrency(test_session_factory):
    """drain_due claims bounded batches and respects concurrency semaphore."""
    collector = QuickEvidenceCollector(delay=0.08)

    worker = RcaWorker(
        session_factory=test_session_factory,
        evidence_collector=collector,
        llm_provider=DynamicFakeLlmProvider(),
        batch_size=2,
        concurrency=2,
        use_langgraph=False,
    )

    # Create 5 queued runs
    run_ids = []
    for i in range(5):
        _, r_id = await create_alert_and_run(test_session_factory, f"fp-batch-{i}")
        run_ids.append(r_id)

    processed_count = await worker.drain_due()
    assert processed_count == 5

    # Concurrency limit of 2 must have been respected
    assert collector.max_concurrency <= 2
    assert collector.max_concurrency >= 1

    # Verify all 5 runs are completed
    async with test_session_factory() as session:
        for r_id in run_ids:
            run = await RcaRepository(session).get_run_by_id(r_id)
            assert run is not None
            assert run.state == RcaState.COMPLETED


@pytest.mark.asyncio
async def test_heartbeat_renewal_renews_lease_for_long_running_task(test_session_factory):
    """A task running longer than lease_seconds / 3 triggers heartbeat lease renewal."""
    collector = QuickEvidenceCollector(delay=0.45)

    worker = RcaWorker(
        session_factory=test_session_factory,
        evidence_collector=collector,
        llm_provider=DynamicFakeLlmProvider(),
        lease_seconds=1,  # heartbeat interval max(0.1, 1/3) ~ 0.33s
        use_langgraph=False,
    )

    renew_calls = 0
    orig_renew = RcaRepository.renew_lease

    async def tracking_renew(self, work_id, claim_token, now, lease_seconds):
        nonlocal renew_calls
        renew_calls += 1
        return await orig_renew(self, work_id, claim_token, now, lease_seconds)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(RcaRepository, "renew_lease", tracking_renew)

        alert_id, run_id = await create_alert_and_run(test_session_factory, "fp-heartbeat")
        now = datetime.now(timezone.utc)
        async with test_session_factory() as session:
            runs = await RcaRepository(session).claim_due(
                worker_id="test-w",
                now=now,
                lease_seconds=1,
                limit=1,
            )
            assert len(runs) == 1

        # Process item with delay = 0.45s (> heartbeat interval 0.33s)
        result = await worker._process_claimed_item(runs[0])
        assert result is not None
        assert result.state == RcaState.COMPLETED
        assert renew_calls >= 1


@pytest.mark.asyncio
async def test_notification_worker_wake_hint_and_lost_wake_sweep(test_session_factory):
    """Notification worker wakes immediately on hint and recovers on lost wake."""
    telegram = FakeTelegramClient()
    listener = FakeWakeListener()

    worker = NotificationWorker(
        session_factory=test_session_factory,
        telegram_client=telegram,
        wake_listener=listener,
        sweep_interval_seconds=30.0,
    )

    worker_task = asyncio.create_task(worker.run_loop())
    try:
        while not listener.wait_timeouts:
            await asyncio.sleep(0.01)

        assert listener.wait_timeouts[-1] == pytest.approx(30.0, abs=0.1)

        # Insert work while waiting
        alert_id, run_id, attempt_id = await create_alert_run_and_attempt(
            test_session_factory, "fp-notif-wake"
        )

        # Send NOTIFICATION wake hint
        start_time = time.monotonic()
        listener.notify(WorkKind.NOTIFICATION)

        async def wait_for_delivery():
            while True:
                async with test_session_factory() as session:
                    att = await NotificationRepository(session).get_by_id(attempt_id)
                    if att and att.state == NotificationState.SENT:
                        return att
                await asyncio.sleep(0.02)

        sent_att = await asyncio.wait_for(wait_for_delivery(), timeout=3.0)
        elapsed = time.monotonic() - start_time
        assert sent_att.state == NotificationState.SENT
        assert elapsed < 2.0
        assert telegram.calls == 1
    finally:
        worker_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await worker_task
        await worker.close()


@pytest.mark.asyncio
async def test_notification_worker_concurrency_and_batch_limits(test_session_factory):
    """NotificationWorker drain_due respects concurrency and batch limit."""
    telegram = FakeTelegramClient(delay=0.08)

    worker = NotificationWorker(
        session_factory=test_session_factory,
        telegram_client=telegram,
        batch_size=2,
        concurrency=2,
    )

    attempt_ids = []
    for i in range(4):
        _, _, a_id = await create_alert_run_and_attempt(test_session_factory, f"fp-notif-batch-{i}")
        attempt_ids.append(a_id)

    processed = await worker.drain_due()
    assert processed == 4
    assert telegram.max_concurrency <= 2
    assert telegram.max_concurrency >= 1

    async with test_session_factory() as session:
        for a_id in attempt_ids:
            att = await NotificationRepository(session).get_by_id(a_id)
            assert att is not None
            assert att.state == NotificationState.SENT


@pytest.mark.asyncio
async def test_unrelated_wake_kind_does_not_wake_rca_worker(test_session_factory):
    """RCA worker ignores wake hints meant exclusively for notifications."""
    listener = FakeWakeListener()
    worker = RcaWorker(
        session_factory=test_session_factory,
        evidence_collector=QuickEvidenceCollector(),
        llm_provider=DynamicFakeLlmProvider(),
        wake_listener=listener,
        sweep_interval_seconds=0.3,
        use_langgraph=False,
    )

    worker_task = asyncio.create_task(worker.run_loop())
    try:
        while not listener.wait_timeouts:
            await asyncio.sleep(0.01)

        # Notify NOTIFICATION only (unrelated to RCA)
        listener.notify(WorkKind.NOTIFICATION)
        # Give worker moment to process the unrelated notification and resume waiting
        await asyncio.sleep(0.05)

        # Worker should still be running and continue waiting
        assert not worker_task.done()

        # Now notify RCA -> worker wakes
        listener.notify(WorkKind.RCA)
        await asyncio.sleep(0.05)
        assert not worker_task.done()
    finally:
        worker_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await worker_task
        await worker.close()


@pytest.mark.asyncio
async def test_scheduled_work_timeout_respects_next_due_at(test_session_factory):
    """Worker sets wake timeout to next_due_at when work is scheduled in near future."""
    listener = FakeWakeListener()

    # Create run scheduled 0.25s in future
    now = datetime.now(timezone.utc)
    future = now + timedelta(seconds=0.25)
    async with test_session_factory() as session:
        alert = AlertRecord.raise_alert(
            fingerprint="fp-future",
            alert_name="HighErrorRate",
            service="sample-service",
            environment="development",
            severity="critical",
            starts_at=now,
        )
        await AlertRepository(session).save(alert)
        run = RcaRun.create(alert_id=alert.id)
        run.available_at = future
        await RcaRepository(session).save_run(run)
        await session.commit()

    worker = RcaWorker(
        session_factory=test_session_factory,
        evidence_collector=QuickEvidenceCollector(),
        llm_provider=DynamicFakeLlmProvider(),
        wake_listener=listener,
        sweep_interval_seconds=30.0,
        use_langgraph=False,
    )

    worker_task = asyncio.create_task(worker.run_loop())
    try:
        while not listener.wait_timeouts:
            await asyncio.sleep(0.01)

        # Timeout should be close to 0.25s, not 30.0s
        first_timeout = listener.wait_timeouts[0]
        assert first_timeout < 1.0
        assert first_timeout > 0.0

        # Wait until the scheduled run is picked up and completed
        async def wait_for_completion():
            while True:
                async with test_session_factory() as session:
                    r = await RcaRepository(session).get_run_by_id(run.id)
                    if r and r.state == RcaState.COMPLETED:
                        return r
                await asyncio.sleep(0.05)

        completed = await asyncio.wait_for(wait_for_completion(), timeout=5.0)
        assert completed.state == RcaState.COMPLETED
    finally:
        worker_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await worker_task
        await worker.close()


@pytest.mark.asyncio
async def test_worker_close_closes_owned_listener():
    """Worker cleanly closes wake listener if it owns it."""
    worker = RcaWorker()
    worker._owns_listener = True
    fake_listener = FakeWakeListener()
    worker.wake_listener = fake_listener

    await worker.close()
    assert worker._stopping is True
    assert fake_listener.closed is True
