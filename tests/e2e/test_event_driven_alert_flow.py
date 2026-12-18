import asyncio
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import time
from typing import Optional
import uuid

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from k8s_incident_agent.alerts.domain import AlertRecord
from k8s_incident_agent.alerts.persistence import AlertRecordModel
from k8s_incident_agent.alerts.repository import AlertRepository
from k8s_incident_agent.alerts.service import AlertService
from k8s_incident_agent.apps.notification_worker import NotificationWorker
from k8s_incident_agent.apps.rca_worker import RcaWorker
from k8s_incident_agent.notifications.domain import (
    NotificationAttempt,
    NotificationChannel,
    NotificationPhase,
    NotificationState,
)
from k8s_incident_agent.notifications.persistence import NotificationAttemptModel, NotificationThreadModel
from k8s_incident_agent.notifications.repository import NotificationRepository
from k8s_incident_agent.notifications.service import NotificationService
from k8s_incident_agent.notifications.telegram import TelegramDeliveryReceipt
from k8s_incident_agent.platform_kernel.database import Base, OutboxEventModel
from k8s_incident_agent.platform_kernel.work_wake import WorkKind
from k8s_incident_agent.rca.domain import RcaReport, RcaRun, RcaState
from k8s_incident_agent.rca.evidence import EvidenceBundle, EvidenceItem
from k8s_incident_agent.rca.persistence import RcaRunModel
from k8s_incident_agent.rca.providers import FakeLlmProvider
from k8s_incident_agent.rca.repository import RcaRepository
from k8s_incident_agent.rca.schemas import RcaAnalysisResult, RootCause


# =========================================================================
# Test Doubles & Fixtures
# =========================================================================

class EventDrivenWakeListener:
    """In-memory wake listener supporting multiple concurrent workers."""

    def __init__(self):
        self.subscribers: list[asyncio.Queue[set[WorkKind]]] = []
        self.closed = False

    def create_subscriber(self) -> "SubscriberListener":
        sub_queue = asyncio.Queue()
        self.subscribers.append(sub_queue)
        return SubscriberListener(self, sub_queue)

    def broadcast(self, *kinds: WorkKind) -> None:
        for q in self.subscribers:
            q.put_nowait(set(kinds))


class SubscriberListener:
    def __init__(self, parent: EventDrivenWakeListener, queue: asyncio.Queue[set[WorkKind]]):
        self.parent = parent
        self.queue = queue
        self.closed = False

    async def wait(self, timeout_seconds: float) -> set[WorkKind]:
        try:
            return await asyncio.wait_for(self.queue.get(), timeout=timeout_seconds)
        except asyncio.TimeoutError:
            return set()

    async def close(self) -> None:
        self.closed = True


class ObservableTelegramBot:
    def __init__(self):
        self.deliveries: list[dict] = []
        self.edits: list[dict] = []

    async def send_message(self, chat_id: str, text: str) -> TelegramDeliveryReceipt:
        msg_id = f"tg-e2e-{len(self.deliveries) + 1}"
        self.deliveries.append({"chat_id": chat_id, "text": text, "id": msg_id})
        return TelegramDeliveryReceipt(message_id=msg_id, status="SENT", error=None)

    async def edit_message(self, chat_id: str, message_id: str, text: str) -> TelegramDeliveryReceipt:
        self.edits.append({"chat_id": chat_id, "message_id": message_id, "text": text})
        return TelegramDeliveryReceipt(message_id=str(message_id), status="SENT", error=None)


class UncertainOutcomeTelegramBot:
    """
    Simulates Telegram receiving and accepting a message, but the HTTP connection
    drops / times out before the client receives the 200 OK receipt.
    """

    def __init__(self):
        self.received_messages: list[dict] = []
        self.fail_next_send_with_uncertainty = False

    async def send_message(self, chat_id: str, text: str) -> TelegramDeliveryReceipt:
        msg_id = f"tg-uncertain-{len(self.received_messages) + 1}"
        # Telegram server accepted and published the message
        self.received_messages.append({"chat_id": chat_id, "text": text, "id": msg_id})

        if self.fail_next_send_with_uncertainty:
            self.fail_next_send_with_uncertainty = False
            # Network connection severed after provider acceptance
            raise TimeoutError("HTTP Connection timed out waiting for Telegram response headers")

        return TelegramDeliveryReceipt(message_id=msg_id, status="SENT", error=None)

    async def edit_message(self, chat_id: str, message_id: str, text: str) -> TelegramDeliveryReceipt:
        return TelegramDeliveryReceipt(message_id=str(message_id), status="SENT", error=None)


class E2EEvidenceCollector:
    async def collect(self, alert):
        return EvidenceBundle(
            alert_id=alert.id,
            window={"start": "2026-09-14T00:00:00Z", "end": "2026-09-14T00:10:00Z"},
            items=[
                EvidenceItem(
                    id="ev-metric-http_requests_5xx_rate",
                    type="METRIC",
                    query_template_id="http_requests_5xx_rate",
                    parameters={"service": alert.service},
                    time_range={"start": "2026-09-14T00:00:00Z", "end": "2026-09-14T00:10:00Z"},
                    checksum="chk-e2e-1",
                    redacted_excerpt="rate(5xx) = 15.2 req/s [CRITICAL SPIKE]",
                ),
                EvidenceItem(
                    id="ev-log-error_logs",
                    type="LOG",
                    query_template_id="error_logs",
                    parameters={"service": alert.service},
                    time_range={"start": "2026-09-14T00:00:00Z", "end": "2026-09-14T00:10:00Z"},
                    checksum="chk-e2e-2",
                    redacted_excerpt="DBConnectionPoolTimeout: timeout waiting for connection [REDACTED]",
                ),
            ],
            unavailable_sources=[],
        )


@pytest.fixture
async def e2e_session_factory(tmp_path):
    db_file = tmp_path / f"e2e_event_flow_{uuid.uuid4().hex}.db"
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{db_file}",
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


@pytest.fixture
def firing_payload():
    path = Path(__file__).parent.parent / "fixtures" / "alertmanager" / "firing.json"
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


@pytest.fixture
def resolved_payload():
    path = Path(__file__).parent.parent / "fixtures" / "alertmanager" / "resolved.json"
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


@pytest.fixture
def valid_llm_json():
    path = Path(__file__).parent.parent / "fixtures" / "llm" / "valid_rca.json"
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


# =========================================================================
# Test 1: Complete Event-Driven Alert Flow (E2E)
# =========================================================================

@pytest.mark.asyncio
async def test_full_event_driven_alert_flow(
    e2e_session_factory, firing_payload, resolved_payload, valid_llm_json
):
    """
    E2E Vertical Slice: Complete Event-Driven Flow.
    Alert Ingestion (FIRING)
      -> Worker Wake
      -> Initial Telegram Delivery (Thread created)
      -> RCA Completion (Enrichment enqueued + wake)
      -> Telegram Edit Enrichment (Same thread updated)
      -> Alert Resolution (RESOLVED enqueued + wake)
      -> Telegram Edit Resolved (Same thread marked recovered)
    """
    wake_bus = EventDrivenWakeListener()
    rca_wake_listener = wake_bus.create_subscriber()
    notif_wake_listener = wake_bus.create_subscriber()

    telegram_bot = ObservableTelegramBot()
    collector = E2EEvidenceCollector()
    llm_provider = FakeLlmProvider(response_payload=valid_llm_json)

    rca_worker = RcaWorker(
        session_factory=e2e_session_factory,
        evidence_collector=collector,
        llm_provider=llm_provider,
        wake_listener=rca_wake_listener,
        sweep_interval_seconds=0.2,
        use_langgraph=False,
    )

    notif_worker = NotificationWorker(
        session_factory=e2e_session_factory,
        telegram_client=telegram_bot,
        wake_listener=notif_wake_listener,
        sweep_interval_seconds=0.2,
    )

    # Start workers in background tasks
    rca_task = asyncio.create_task(rca_worker.run_loop())
    notif_task = asyncio.create_task(notif_worker.run_loop())

    try:
        # Give workers a brief moment to initialize and enter wake_listener.wait()
        await asyncio.sleep(0.05)

        # -------------------------------------------------------------
        # 1. Ingest FIRING alert
        # -------------------------------------------------------------
        async with e2e_session_factory() as session:
            service = AlertService(session)
            resp = await service.ingest_alertmanager_payload(firing_payload)
            assert resp.accepted == 1

        # Broadcast wakes simulating PostgreSQL transaction commit
        wake_bus.broadcast(WorkKind.RCA, WorkKind.NOTIFICATION)

        # -------------------------------------------------------------
        # 2. Wait for INITIAL notification delivery
        # -------------------------------------------------------------
        async def wait_for_initial_delivery():
            while True:
                async with e2e_session_factory() as session:
                    thread = (await session.execute(select(NotificationThreadModel))).scalar_one_or_none()
                    if thread is not None and len(telegram_bot.deliveries) >= 1:
                        return telegram_bot.deliveries[0], thread
                await asyncio.sleep(0.02)

        initial_msg, thread = await asyncio.wait_for(wait_for_initial_delivery(), timeout=5.0)
        assert "FIRING" in initial_msg["text"]
        assert "RCA in progress" in initial_msg["text"]
        provider_msg_id = initial_msg["id"]
        assert thread.provider_message_id == provider_msg_id
        assert thread.current_phase == "INITIAL"

        # -------------------------------------------------------------
        # 3. Wait for RCA Worker to complete analysis and trigger ENRICHMENT
        # -------------------------------------------------------------
        async def wait_for_enrichment_edit():
            while True:
                async with e2e_session_factory() as session:
                    thread = (await session.execute(select(NotificationThreadModel))).scalar_one_or_none()
                    if thread is not None and thread.current_phase == "ENRICHMENT" and len(telegram_bot.edits) >= 1:
                        return telegram_bot.edits[0], thread
                await asyncio.sleep(0.05)

        enrichment_edit, thread_enriched = await asyncio.wait_for(wait_for_enrichment_edit(), timeout=5.0)
        assert enrichment_edit["message_id"] == provider_msg_id
        assert "Database connection pool exhaustion" in enrichment_edit["text"]
        assert len(telegram_bot.deliveries) == 1  # No duplicate message!
        assert thread_enriched.current_phase == "ENRICHMENT"

        # -------------------------------------------------------------
        # 4. Ingest RESOLVED alert
        # -------------------------------------------------------------
        async with e2e_session_factory() as session:
            service = AlertService(session)
            resp_res = await service.ingest_alertmanager_payload(resolved_payload)
            assert resp_res.resolved == 1

        wake_bus.broadcast(WorkKind.NOTIFICATION)

        # -------------------------------------------------------------
        # 5. Wait for RESOLVED notification edit
        # -------------------------------------------------------------
        async def wait_for_resolved_edit():
            while True:
                async with e2e_session_factory() as session:
                    thread = (await session.execute(select(NotificationThreadModel))).scalar_one_or_none()
                    if thread is not None and thread.current_phase == "RESOLVED" and len(telegram_bot.edits) >= 2:
                        return telegram_bot.edits[1], thread
                await asyncio.sleep(0.02)

        resolved_edit, thread_resolved = await asyncio.wait_for(wait_for_resolved_edit(), timeout=5.0)
        assert resolved_edit["message_id"] == provider_msg_id
        assert "RESOLVED" in resolved_edit["text"]
        assert "Incident resolved" in resolved_edit["text"]
        assert thread_resolved.current_phase == "RESOLVED"

        # Final assertions: exactly 1 message delivered, exactly 2 progressive edits
        assert len(telegram_bot.deliveries) == 1
        assert len(telegram_bot.edits) == 2

        # Verify no outbox table rows were ever created
        async with e2e_session_factory() as session:
            outbox_count = (await session.execute(select(func.count(OutboxEventModel.event_id)))).scalar_one()
            assert outbox_count == 0

    finally:
        rca_task.cancel()
        notif_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await rca_task
        with pytest.raises(asyncio.CancelledError):
            await notif_task
        await rca_worker.close()
        await notif_worker.close()


# =========================================================================
# Step 5: Telegram Uncertain-Outcome Test (At-least-once Boundary)
# =========================================================================

@pytest.mark.asyncio
async def test_telegram_uncertain_outcome_at_least_once_delivery_and_fencing(
    e2e_session_factory,
):
    """
    Step 5: Telegram uncertain-outcome test.
    Context: Network cuts out AFTER Telegram accepted the HTTP request (timeout waiting for response).
    Assert:
    - At-least-once delivery boundary: Telegram may receive a duplicate message on retry.
    - Token fencing guarantees only the winning attempt commits and stale workers cannot corrupt DB state.
    """
    bot = UncertainOutcomeTelegramBot()
    alert_id = f"alert-uncertain-{uuid.uuid4().hex[:8]}"
    run_id = f"run-uncertain-{uuid.uuid4().hex[:8]}"
    now = datetime.now(timezone.utc)

    # 1. Setup alert, completed run, and pending notification attempt
    async with e2e_session_factory() as session:
        alert = AlertRecord.raise_alert(
            fingerprint="fp-uncertain-outcome",
            alert_name="ServiceUnreachable",
            service="gateway-service",
            environment="production",
            severity="critical",
            starts_at=now,
        )
        alert.id = alert_id
        await AlertRepository(session).save(alert)

        run = RcaRun.create(alert_id=alert_id)
        run.id = run_id
        run.transition_to(RcaState.COMPLETED)
        await RcaRepository(session).save_run(run)

        attempt = NotificationAttempt.create(
            channel=NotificationChannel.TELEGRAM,
            alert_id=alert_id,
            run_id=run_id,
            phase=NotificationPhase.INITIAL,
            source_revision=1,
            template_version="v1",
        )
        attempt.available_at = now - timedelta(seconds=1)
        await NotificationRepository(session).save(attempt)
        await session.commit()
        attempt_id = attempt.id

    # 2. Worker 1 claims attempt with token A and lease 5s
    async with e2e_session_factory() as session:
        notif_repo = NotificationRepository(session)
        claimed_w1 = await notif_repo.claim_due(
            worker_id="worker-tg-1",
            now=now,
            lease_seconds=5,
            limit=1,
        )
        assert len(claimed_w1) == 1
        item_w1 = claimed_w1[0]
        token_a = item_w1.claim_token
        assert token_a is not None

    # Simulate network timeout AFTER Telegram accepted the message
    bot.fail_next_send_with_uncertainty = True

    worker_1 = NotificationWorker(
        session_factory=e2e_session_factory,
        telegram_client=bot,
        worker_id="worker-tg-1",
    )

    # Worker 1 attempts delivery: Telegram accepts the message, but HTTP connection times out
    # Worker 1 transitions the attempt to RETRYING and records the error
    await worker_1._process_claimed_item(item_w1)

    # Prove Telegram DID receive message 1
    assert len(bot.received_messages) == 1
    assert bot.received_messages[0]["id"] == "tg-uncertain-1"

    # In DB, Worker 1 recorded retryable error and cleared claim token
    async with e2e_session_factory() as session:
        att = await NotificationRepository(session).get_by_id(attempt_id)
        assert att.state == NotificationState.RETRYING
        assert att.claim_token is None
        assert "timed out" in att.last_error.lower()
        retry_time = att.available_at

    # 3. Time advances past retry available_at: Worker 2 claims the attempt with token B
    advance_time = retry_time + timedelta(seconds=1)
    async with e2e_session_factory() as session:
        notif_repo = NotificationRepository(session)
        claimed_w2 = await notif_repo.claim_due(
            worker_id="worker-tg-2",
            now=advance_time,
            lease_seconds=300,
            limit=1,
        )
        assert len(claimed_w2) == 1
        item_w2 = claimed_w2[0]
        token_b = item_w2.claim_token
        assert token_b is not None
        assert token_b != token_a

    # Worker 2 sends successfully
    worker_2 = NotificationWorker(
        session_factory=e2e_session_factory,
        telegram_client=bot,
        worker_id="worker-tg-2",
    )
    res2 = await worker_2._process_claimed_item(item_w2)
    assert res2.state == NotificationState.SENT

    # Assert At-Least-Once Boundary:
    # Telegram received a 2nd message because Telegram does not support idempotency keys
    assert len(bot.received_messages) == 2
    assert bot.received_messages[1]["id"] == "tg-uncertain-2"

    # DB records the successful completion with token B
    async with e2e_session_factory() as session:
        thread = (await session.execute(select(NotificationThreadModel))).scalar_one()
        assert thread.provider_message_id == "tg-uncertain-2"

        # 4. Now prove token fencing:
        # If Worker 1 "wakes up" and attempts to complete the attempt with stale token A
        notif_repo = NotificationRepository(session)
        stale_complete = await notif_repo.complete_attempt_fenced(
            attempt_id=attempt_id,
            claim_token=token_a,
            state=NotificationState.SENT,
            provider_message_id="tg-uncertain-1",
            now=advance_time + timedelta(seconds=10),
        )
        # MUST return False (0 rows updated / fenced out)
        assert stale_complete is False, "Worker 1 with stale token A must be fenced out"

        # Verify thread still points to Worker 2's message ID
        thread_after = (await session.execute(select(NotificationThreadModel))).scalar_one()
        assert thread_after.provider_message_id == "tg-uncertain-2"
