"""Integration tests for MongoDB Notification queue, lease recovery, backoff, attempt cap, and progressive threads."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional
import uuid
import pytest

from k8s_incident_agent.alerts.domain import AlertRecord, AlertStatus
from k8s_incident_agent.alerts.repository import AlertRepository
from k8s_incident_agent.alerts.schema import collection_specs as alert_specs
from k8s_incident_agent.notifications.domain import (
    NotificationAttempt,
    NotificationChannel,
    NotificationPhase,
    NotificationState,
    NotificationThread,
)
from k8s_incident_agent.notifications.repository import NotificationRepository
from k8s_incident_agent.notifications.schema import collection_specs as notif_specs
from k8s_incident_agent.notifications.service import NotificationService
from k8s_incident_agent.notifications.telegram import TelegramDeliveryReceipt
from k8s_incident_agent.platform_kernel.mongo_schema import ensure_schema
from k8s_incident_agent.rca.domain import RcaReport, RcaRun, RcaState
from k8s_incident_agent.rca.repository import RcaRepository
from k8s_incident_agent.rca.schema import collection_specs as rca_specs


class FakeTelegramClient:
    def __init__(self, fail_first_n: int = 0):
        self.sent_messages: list[dict] = []
        self.edited_messages: list[dict] = []
        self._msg_counter = 0
        self.fail_first_n = fail_first_n
        self.calls = 0

    async def send_message(self, chat_id: str, text: str, *args, **kwargs) -> TelegramDeliveryReceipt:
        self.calls += 1
        if self.calls <= self.fail_first_n:
            return TelegramDeliveryReceipt(message_id=None, status="RETRYING", error="Transient error")
        self._msg_counter += 1
        msg_id = f"tg-msg-{self._msg_counter}"
        self.sent_messages.append({"chat_id": chat_id, "text": text, "id": msg_id})
        return TelegramDeliveryReceipt(message_id=msg_id, status="SENT")

    async def edit_message(self, chat_id: str, message_id: str, text: str, *args, **kwargs) -> TelegramDeliveryReceipt:
        self.calls += 1
        if self.calls <= self.fail_first_n:
            return TelegramDeliveryReceipt(message_id=None, status="RETRYING", error="Transient error")
        self.edited_messages.append({"chat_id": chat_id, "message_id": message_id, "text": text})
        return TelegramDeliveryReceipt(message_id=str(message_id), status="SENT")


@pytest.fixture
async def setup_mongo_notif(mongo_db):
    await ensure_schema(mongo_db, alert_specs())
    await ensure_schema(mongo_db, rca_specs())
    await ensure_schema(mongo_db, notif_specs())
    return mongo_db


@pytest.mark.asyncio
async def test_mongo_notification_lease_recovery(setup_mongo_notif):
    """Expired leases in SENDING state are reset to PENDING and unassigned."""
    db = setup_mongo_notif
    repo = NotificationRepository(db)
    now = datetime.now(timezone.utc)

    attempt = NotificationAttempt.create(
        channel=NotificationChannel.TELEGRAM,
        alert_id=f"alt-{uuid.uuid4().hex[:8]}",
        run_id=f"run-{uuid.uuid4().hex[:8]}",
        phase=NotificationPhase.INITIAL,
    )
    attempt.state = NotificationState.SENDING
    attempt.claim_token = "stale-token-123"
    attempt.claimed_by = "worker-stale"
    attempt.claimed_at = now - timedelta(minutes=5)
    attempt.lease_expires_at = now - timedelta(seconds=10)  # expired
    await repo.save(attempt)

    # Recover expired leases
    recovered_count = await repo.recover_expired_leases(now)
    assert recovered_count == 1

    updated = await repo.get_by_id(attempt.id)
    assert updated is not None
    assert updated.state == NotificationState.PENDING
    assert updated.claim_token is None
    assert updated.claimed_by is None
    assert updated.lease_expires_at is None


@pytest.mark.asyncio
async def test_mongo_notification_retry_backoff_and_exhaustion(setup_mongo_notif):
    """Delivery failure triggers retry with backoff, and eventually exhausts retry budget."""
    db = setup_mongo_notif
    now = datetime.now(timezone.utc)
    alert_repo = AlertRepository(db)
    rca_repo = RcaRepository(db)
    notif_repo = NotificationRepository(db)

    alert = AlertRecord(
        id=f"alt-retry-{uuid.uuid4().hex[:8]}",
        fingerprint=f"fp-{uuid.uuid4().hex[:8]}",
        alert_name="HighLatency",
        service="payment",
        environment="production",
        severity="critical",
        status=AlertStatus.FIRING,
        starts_at=now,
        labels={"service": "payment"},
        annotations={"summary": "High latency"},
    )
    await alert_repo.save(alert)

    run = RcaRun(
        id=f"run-retry-{uuid.uuid4().hex[:8]}",
        alert_id=alert.id,
        analysis_version=1,
        state=RcaState.COMPLETED,
        started_at=now,
        completed_at=now,
        report=RcaReport(
            id=f"report-{uuid.uuid4().hex[:8]}",
            run_id="",
            summary="Root cause found",
            root_causes=[{"rank": 1, "title": "DB connection pool", "explanation": "DB connection pool", "confidence": 0.8, "evidence_ids": []}],
            suggested_actions=[],
            missing_data=[],
            overall_confidence=0.8,
        ),
    )
    run.report.run_id = run.id
    await rca_repo.save_run(run)

    fake_tg = FakeTelegramClient(fail_first_n=10)
    service = NotificationService(
        db=db,
        telegram_client=fake_tg,
        now_fn=lambda: now,
    )

    attempt = NotificationAttempt.create(
        channel=NotificationChannel.TELEGRAM,
        alert_id=alert.id,
        run_id=run.id,
        phase=NotificationPhase.INITIAL,
    )
    await notif_repo.save(attempt)

    # Attempt 1 -> fails and switches to RETRYING with future available_at
    claimed = await notif_repo.claim_by_id(attempt.id, worker_id="worker-1", now=now)
    assert claimed is not None

    res1 = await service.deliver_attempt(claimed.id, claim_token=claimed.claim_token)
    assert res1 is not None
    assert res1.state == NotificationState.RETRYING
    assert res1.attempt == 1
    assert res1.available_at is not None
    assert res1.available_at > now

    # Set attempt count to MAX_ATTEMPTS (3)
    res1.attempt = 3
    await notif_repo.save(res1)

    # Claim and deliver again -> exhausts budget, becomes FAILED
    claimed2 = await notif_repo.claim_by_id(res1.id, worker_id="worker-1", now=now)
    assert claimed2 is not None

    res2 = await service.deliver_attempt(claimed2.id, claim_token=claimed2.claim_token)
    assert res2 is not None
    assert res2.state == NotificationState.FAILED
    assert "exhausted" in (res2.last_error or "").lower()


@pytest.mark.asyncio
async def test_mongo_notification_supersede_on_revision(setup_mongo_notif):
    """Pending attempts for older revisions are superseded when newer alert revisions arrive."""
    db = setup_mongo_notif
    repo = NotificationRepository(db)
    now = datetime.now(timezone.utc)
    alert_id = f"alt-sup-{uuid.uuid4().hex[:8]}"

    # Attempt revision 1 (pending)
    att1 = NotificationAttempt.create(
        channel=NotificationChannel.TELEGRAM,
        alert_id=alert_id,
        run_id=f"run-1-{uuid.uuid4().hex[:8]}",
        phase=NotificationPhase.INITIAL,
        source_revision=1,
    )
    await repo.save(att1)

    # Revision 2 arrives: supersede older pending attempts
    count = await repo.supersede_pending_attempts(
        alert_id=alert_id,
        newer_than_revision=1,
    )
    assert count == 1

    fresh1 = await repo.get_by_id(att1.id)
    assert fresh1 is not None
    assert fresh1.state == NotificationState.SUPERSEDED

    # Worker claim_due should not claim superseded attempts
    due = await repo.claim_due(worker_id="worker-test", now=now, lease_seconds=30, limit=10)
    assert all(item.id != att1.id for item in due)


@pytest.mark.asyncio
async def test_mongo_notification_progressive_thread_lifecycle(setup_mongo_notif):
    """INITIAL sends a new telegram message, ENRICHMENT edits the same thread."""
    db = setup_mongo_notif
    now = datetime.now(timezone.utc)
    alert_repo = AlertRepository(db)
    rca_repo = RcaRepository(db)
    notif_repo = NotificationRepository(db)

    alert = AlertRecord(
        id=f"alt-prog-{uuid.uuid4().hex[:8]}",
        fingerprint=f"fp-prog-{uuid.uuid4().hex[:8]}",
        alert_name="PodCrashLoopBackOff",
        service="ingress",
        environment="production",
        severity="warning",
        status=AlertStatus.FIRING,
        starts_at=now,
        labels={"service": "ingress"},
        annotations={"summary": "Pod crashing"},
    )
    await alert_repo.save(alert)

    run = RcaRun(
        id=f"run-prog-{uuid.uuid4().hex[:8]}",
        alert_id=alert.id,
        analysis_version=1,
        state=RcaState.COMPLETED,
        started_at=now,
        completed_at=now,
        report=RcaReport(
            id=f"report-{uuid.uuid4().hex[:8]}",
            run_id="",
            summary="Crash due to OOMKilled",
            root_causes=[{"rank": 1, "title": "Memory limit too low", "explanation": "Memory limit too low", "confidence": 0.8, "evidence_ids": []}],
            suggested_actions=[],
            missing_data=[],
            overall_confidence=0.8,
        ),
    )
    run.report.run_id = run.id
    await rca_repo.save_run(run)

    fake_tg = FakeTelegramClient()
    service = NotificationService(
        db=db,
        telegram_client=fake_tg,
        now_fn=lambda: now,
    )

    # Phase 1: INITIAL delivery
    init_attempt = NotificationAttempt.create(
        channel=NotificationChannel.TELEGRAM,
        alert_id=alert.id,
        run_id=run.id,
        phase=NotificationPhase.INITIAL,
    )
    await notif_repo.save(init_attempt)

    claimed_init = await notif_repo.claim_by_id(init_attempt.id, worker_id="worker-prog", now=now)
    assert claimed_init is not None

    sent_init = await service.deliver_attempt(claimed_init.id, claim_token=claimed_init.claim_token)
    assert sent_init is not None
    assert sent_init.state == NotificationState.SENT
    assert len(fake_tg.sent_messages) == 1
    initial_msg_id = fake_tg.sent_messages[0]["id"]

    # Thread record persisted
    thread = await notif_repo.get_thread(run_id=run.id, channel=NotificationChannel.TELEGRAM)
    assert thread is not None
    assert thread.provider_message_id == initial_msg_id
    assert thread.current_phase == NotificationPhase.INITIAL

    # Phase 2: ENRICHMENT delivery edits existing message
    enrich_attempt = NotificationAttempt.create(
        channel=NotificationChannel.TELEGRAM,
        alert_id=alert.id,
        run_id=run.id,
        phase=NotificationPhase.ENRICHMENT,
    )
    await notif_repo.save(enrich_attempt)

    claimed_enrich = await notif_repo.claim_by_id(enrich_attempt.id, worker_id="worker-prog", now=now)
    assert claimed_enrich is not None

    sent_enrich = await service.deliver_attempt(claimed_enrich.id, claim_token=claimed_enrich.claim_token)
    assert sent_enrich is not None
    assert sent_enrich.state == NotificationState.SENT
    assert len(fake_tg.edited_messages) == 1
    assert fake_tg.edited_messages[0]["message_id"] == initial_msg_id

    # Thread updated
    updated_thread = await notif_repo.get_thread(run_id=run.id, channel=NotificationChannel.TELEGRAM)
    assert updated_thread is not None
    assert updated_thread.current_phase == NotificationPhase.ENRICHMENT
