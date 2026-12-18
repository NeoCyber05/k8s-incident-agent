from datetime import datetime, timezone
import pytest
from tests.mongo_seed import flush
from k8s_incident_agent.platform_kernel.mongo import commit_unit

from k8s_incident_agent.alerts.domain import AlertRecord
from k8s_incident_agent.alerts.repository import AlertRepository
from k8s_incident_agent.apps.notification_worker import NotificationWorker
from k8s_incident_agent.notifications.domain import NotificationAttempt, NotificationChannel, NotificationState
from k8s_incident_agent.notifications.repository import NotificationRepository
from k8s_incident_agent.notifications.telegram import TelegramDeliveryReceipt
from k8s_incident_agent.platform_kernel.events import EventEnvelope
from k8s_incident_agent.rca.domain import RcaReport, RcaRun, RcaState
from k8s_incident_agent.rca.repository import RcaRepository


class FakeTelegramClient:
    def __init__(self, should_fail_status=None):
        self.sent_messages = []
        self.should_fail_status = should_fail_status

    async def send_message(self, chat_id: str, text: str) -> TelegramDeliveryReceipt:
        if self.should_fail_status == 429:
            return TelegramDeliveryReceipt(
                message_id=None,
                status="RETRYING",
                error="Rate limited by Telegram (429)",
            )
        elif self.should_fail_status == 400:
            return TelegramDeliveryReceipt(
                message_id=None,
                status="FAILED",
                error="Bad Request: chat not found (400)",
            )

        msg_id = f"tg-msg-{len(self.sent_messages) + 1}"
        self.sent_messages.append({"chat_id": chat_id, "text": text, "id": msg_id})
        return TelegramDeliveryReceipt(message_id=msg_id, status="SENT", error=None)


@pytest.fixture
async def test_session_factory(mongo_session_factory):
    factory = mongo_session_factory
    yield factory



@pytest.mark.asyncio
async def test_duplicate_notification_event_sends_one_telegram_message(test_session_factory):
    # Setup alert and completed RCA run in DB
    alert_id = "alert-tg-test-1"
    run_id = "run-tg-test-1"

    async with test_session_factory() as session:
        alert = AlertRecord.raise_alert(
            fingerprint="fp-tg-1",
            alert_name="HighErrorRate",
            service="sample-service",
            environment="development",
            severity="critical",
            starts_at=datetime.now(timezone.utc),
        )
        alert.id = alert_id
        await AlertRepository(session).save(alert)

        run = RcaRun.create(alert_id=alert_id, analysis_version=1)
        run.id = run_id
        run.transition_to(RcaState.COMPLETED)
        await RcaRepository(session).save_run(run)

        report = RcaReport(
            id="rep-tg-1",
            run_id=run_id,
            summary="High error rate caused by connection timeout",
            root_causes=[{"rank": 1, "title": "DB Timeout", "explanation": "Pool full", "confidence": 0.9, "evidence_ids": ["ev-1"]}],
            suggested_actions=[{"priority": 1, "action": "Restart pool", "reason": "Clear deadlock", "risk": "LOW"}],
            missing_data=[],
            overall_confidence=0.9,
        )
        await RcaRepository(session).save_report(report)
        await flush(session)

    envelope = EventEnvelope(
        event_id="evt-notif-100",
        event_type="notifications.requested.v1",
        partition_key=alert_id,
        data={"alert_id": alert_id, "run_id": run_id, "summary": "DB Timeout"},
    )

    fake_telegram = FakeTelegramClient()
    worker = NotificationWorker(session_factory=test_session_factory, telegram_client=fake_telegram)

    # First dispatch
    await worker.process_notification_envelope(envelope)
    assert len(fake_telegram.sent_messages) == 1

    # Second dispatch (replay)
    await worker.process_notification_envelope(envelope)
    assert len(fake_telegram.sent_messages) == 1  # Dedup prevents second send

    # Verify attempt in DB
    async with test_session_factory() as session:
        notif_repo = NotificationRepository(session)
        notif = await notif_repo.get_by_alert_id(alert_id)
        assert notif is not None
        assert notif.state == NotificationState.SENT
        assert notif.provider_message_id == "tg-msg-1"
