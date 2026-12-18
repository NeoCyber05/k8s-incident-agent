"""MongoDB wake-driven background workers (RcaWorker & NotificationWorker) tests.

Reworked from legacy test_wake_driven_workers.py to use MongoDB and Mongo change stream wake mechanics.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import time
from typing import Optional
import uuid

import pytest

from k8s_incident_agent.alerts.domain import AlertRecord
from k8s_incident_agent.alerts.repository import AlertRepository
from k8s_incident_agent.apps.notification_worker import NotificationWorker
from k8s_incident_agent.apps.rca_worker import RcaWorker
from k8s_incident_agent.notifications.domain import (
    NotificationAttempt,
    NotificationChannel,
    NotificationPhase,
    NotificationState,
)
from k8s_incident_agent.notifications.repository import NotificationRepository
from k8s_incident_agent.notifications.telegram import TelegramDeliveryReceipt
from k8s_incident_agent.platform_kernel.work_wake import WorkKind
from k8s_incident_agent.rca.domain import RcaReport, RcaRun, RcaState
from k8s_incident_agent.rca.evidence import EvidenceBundle, EvidenceItem
from k8s_incident_agent.rca.repository import RcaRepository
from k8s_incident_agent.rca.schemas import RcaAnalysisResult, RootCause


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


async def create_alert_and_run(db, fingerprint="fp-1"):
    now = datetime.now(timezone.utc) - timedelta(seconds=1)
    alert = AlertRecord.raise_alert(
        fingerprint=fingerprint,
        alert_name="HighErrorRate",
        service="sample-service",
        environment="development",
        severity="critical",
        starts_at=now,
    )
    await AlertRepository(db).save(alert)
    run = RcaRun.create(alert_id=alert.id)
    run.available_at = now
    await RcaRepository(db).save_run(run)
    return alert.id, run.id


async def create_alert_run_and_attempt(db, fingerprint="fp-notif-1"):
    now = datetime.now(timezone.utc) - timedelta(seconds=1)
    alert = AlertRecord.raise_alert(
        fingerprint=fingerprint,
        alert_name="HighErrorRate",
        service="sample-service",
        environment="development",
        severity="critical",
        starts_at=now,
    )
    await AlertRepository(db).save(alert)

    run = RcaRun.create(alert_id=alert.id)
    run.transition_to(RcaState.COMPLETED)
    await RcaRepository(db).save_run(run)

    attempt = NotificationAttempt.create(
        alert_id=alert.id,
        run_id=run.id,
        channel=NotificationChannel.TELEGRAM,
        phase=NotificationPhase.INITIAL,
    )
    attempt.available_at = now
    await NotificationRepository(db).save(attempt)
    return alert.id, run.id, attempt.id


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


@pytest.mark.mongo
async def test_wake_hint_wakes_rca_worker_immediately_without_waiting_for_sweep(mongo_db):
    listener = FakeWakeListener()
    worker = RcaWorker(
        db=mongo_db,
        evidence_collector=QuickEvidenceCollector(),
        llm_provider=DynamicFakeLlmProvider(),
        wake_listener=listener,
        sweep_interval_seconds=30.0,
        use_langgraph=False,
    )

    alert_id, run_id = await create_alert_and_run(mongo_db, "fp-wake-1")
    listener.notify(WorkKind.RCA)

    result = await worker.process_next()
    assert result is not None
    assert result.id == run_id
    assert result.state == RcaState.COMPLETED
    await worker.close()


@pytest.mark.mongo
async def test_notification_worker_wake_hint(mongo_db):
    listener = FakeWakeListener()
    telegram = FakeTelegramClient()
    worker = NotificationWorker(
        db=mongo_db,
        telegram_client=telegram,
        wake_listener=listener,
        sweep_interval_seconds=30.0,
    )

    alert_id, run_id, attempt_id = await create_alert_run_and_attempt(mongo_db, "fp-notif-wake-1")
    listener.notify(WorkKind.NOTIFICATION)

    result = await worker.process_next()
    assert result is not None
    assert result.id == attempt_id
    assert result.state == NotificationState.SENT
    assert telegram.calls == 1
    await worker.close()
