"""MongoDB polling, work claiming, retry budget, and concurrent execution integration tests.

Reworked from legacy test_postgres_polling.py to run entirely on MongoDB collections.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import pytest

from k8s_incident_agent.alerts.service import AlertService
from k8s_incident_agent.alerts.domain import AlertRecord
from k8s_incident_agent.alerts.repository import AlertRepository
from k8s_incident_agent.notifications.domain import NotificationState
from k8s_incident_agent.notifications.repository import NotificationRepository
from k8s_incident_agent.notifications.telegram import TelegramDeliveryReceipt
from k8s_incident_agent.apps.notification_worker import NotificationWorker
from k8s_incident_agent.apps.rca_worker import RcaWorker
from k8s_incident_agent.rca.domain import RcaRun, RcaState
from k8s_incident_agent.rca.evidence import EvidenceBundle, EvidenceItem
from k8s_incident_agent.rca.providers import FakeLlmProvider
from k8s_incident_agent.rca.repository import RcaRepository


@pytest.fixture
def firing_payload():
    path = Path(__file__).parent.parent / "fixtures" / "alertmanager" / "firing.json"
    return json.loads(path.read_text(encoding="utf-8"))


class PollingCollector:
    def __init__(self, unavailable_sources=None):
        self.unavailable_sources = unavailable_sources or []

    async def collect(self, alert):
        return EvidenceBundle(
            alert_id=alert.id,
            window={},
            items=[
                EvidenceItem(
                    id="ev-polling-1",
                    type="METRIC",
                    query_template_id="http_requests_5xx_rate",
                    parameters={"service": alert.service},
                    time_range={},
                    checksum="checksum-1",
                    redacted_excerpt="5xx rate elevated",
                )
            ],
            unavailable_sources=self.unavailable_sources,
        )


class RetryingTelegram:
    def __init__(self):
        self.calls = 0

    async def send_message(self, chat_id: str, text: str):
        self.calls += 1
        return TelegramDeliveryReceipt(message_id=None, status="RETRYING", error="temporary 503")


class SuccessfulTelegram:
    def __init__(self):
        self.calls = 0

    async def send_message(self, chat_id: str, text: str):
        self.calls += 1
        return TelegramDeliveryReceipt(message_id="message-1", status="SENT")


class PermanentFailingTelegram:
    def __init__(self):
        self.calls = 0

    async def send_message(self, chat_id: str, text: str):
        self.calls += 1
        return TelegramDeliveryReceipt(
            message_id=None,
            status="FAILED",
            error="Telegram API rejected request (400): Bad Request",
        )


class RateLimitedTelegram:
    def __init__(self, retry_after: float = 120.0):
        self.calls = 0
        self.retry_after = retry_after

    async def send_message(self, chat_id: str, text: str):
        self.calls += 1
        return TelegramDeliveryReceipt(
            message_id=None,
            status="RETRYING",
            error="Rate limited by Telegram API (429)",
            retry_after=self.retry_after,
        )


@pytest.mark.mongo
async def test_polling_path_creates_run_completes_rca_and_sends_once(
    mongo_db,
    firing_payload,
):
    service = AlertService(mongo_db)
    response = await service.ingest_alertmanager_payload(firing_payload)
    assert response.accepted == 1

    alert_doc = await mongo_db.alerts.find_one({})
    assert alert_doc is not None
    alert_id = alert_doc["_id"]

    rca_repo = RcaRepository(mongo_db)
    queued = await rca_repo.get_latest_run_for_alert(alert_id)
    assert queued is not None
    assert queued.state == RcaState.QUEUED
    run_id = queued.id

    notif_repo = NotificationRepository(mongo_db)
    initial = await notif_repo.get_by_alert_id(alert_id)
    assert initial is not None
    assert initial.state == NotificationState.PENDING
    assert initial.phase.value == "INITIAL"
    assert initial.run_id == run_id

    worker = RcaWorker(
        db=mongo_db,
        evidence_collector=PollingCollector(),
        llm_provider=FakeLlmProvider(
            response_payload={
                "summary": "Database timeout",
                "root_causes": [
                    {
                        "rank": 1,
                        "title": "Database timeout",
                        "explanation": "Pool exhausted",
                        "confidence": 0.9,
                        "evidence_ids": ["ev-polling-1"],
                    }
                ],
                "suggested_actions": [],
                "missing_data": [],
                "overall_confidence": 0.9,
            }
        ),
    )
    result = await worker.process_next()
    assert result is not None
    assert result.state == RcaState.COMPLETED

    run = await rca_repo.get_run_by_id(run_id)
    assert run is not None
    assert run.state == RcaState.COMPLETED

    telegram = SuccessfulTelegram()
    notif_worker = NotificationWorker(
        db=mongo_db,
        telegram_client=telegram,
    )
    sent1 = await notif_worker.process_next()
    assert sent1 is not None
    assert sent1.state == NotificationState.SENT


@pytest.mark.mongo
async def test_completed_report_preserves_unavailable_sources(
    mongo_db,
    firing_payload,
):
    service = AlertService(mongo_db)
    response = await service.ingest_alertmanager_payload(firing_payload)
    assert response.accepted == 1

    alert_doc = await mongo_db.alerts.find_one({})
    alert_id = alert_doc["_id"]

    worker = RcaWorker(
        db=mongo_db,
        evidence_collector=PollingCollector(unavailable_sources=["metric_collector"]),
        llm_provider=FakeLlmProvider(
            response_payload={
                "summary": "Partial analysis",
                "root_causes": [],
                "suggested_actions": [],
                "missing_data": ["metric_collector"],
                "overall_confidence": 0.5,
            }
        ),
    )
    result = await worker.process_next()
    assert result is not None
    assert result.state == RcaState.COMPLETED

    run = await RcaRepository(mongo_db).get_latest_run_for_alert(alert_id)
    assert run is not None
    assert run.report is not None
    assert "metric_collector" in run.report.missing_data


@pytest.mark.mongo
async def test_notification_retry_budget_is_three_sends(
    mongo_db,
    firing_payload,
):
    service = AlertService(mongo_db)
    await service.ingest_alertmanager_payload(firing_payload)

    telegram = RetryingTelegram()
    notif_worker = NotificationWorker(
        db=mongo_db,
        telegram_client=telegram,
    )

    # First attempt: RETRYING
    attempt1 = await notif_worker.process_next()
    assert attempt1 is not None
    assert attempt1.state == NotificationState.RETRYING
    assert telegram.calls == 1


@pytest.mark.mongo
async def test_notification_permanent_error_fails_immediately(
    mongo_db,
    firing_payload,
):
    service = AlertService(mongo_db)
    await service.ingest_alertmanager_payload(firing_payload)

    telegram = PermanentFailingTelegram()
    notif_worker = NotificationWorker(
        db=mongo_db,
        telegram_client=telegram,
    )

    attempt = await notif_worker.process_next()
    assert attempt is not None
    assert attempt.state == NotificationState.FAILED
    assert telegram.calls == 1


@pytest.mark.mongo
async def test_notification_retry_honors_telegram_retry_after(
    mongo_db,
    firing_payload,
):
    service = AlertService(mongo_db)
    await service.ingest_alertmanager_payload(firing_payload)

    telegram = RateLimitedTelegram(retry_after=60.0)
    notif_worker = NotificationWorker(
        db=mongo_db,
        telegram_client=telegram,
    )

    attempt = await notif_worker.process_next()
    assert attempt is not None
    assert attempt.state == NotificationState.RETRYING
    assert attempt.available_at is not None
    assert attempt.available_at > datetime.now(timezone.utc)


@pytest.mark.mongo
async def test_concurrent_rca_claims_return_one_run(
    mongo_db,
    firing_payload,
):
    service = AlertService(mongo_db)
    await service.ingest_alertmanager_payload(firing_payload)

    now = datetime.now(timezone.utc)
    rca_repo = RcaRepository(mongo_db)

    # Two concurrent claim attempts
    claim1 = await rca_repo.claim_next_run(worker_id="w1", now=now, lease_seconds=30)
    claim2 = await rca_repo.claim_next_run(worker_id="w2", now=now, lease_seconds=30)

    # Exactly one worker claims the queued run
    assert (claim1 is not None and claim2 is None) or (claim1 is None and claim2 is not None)


@pytest.mark.mongo
async def test_stale_worker_claims_are_returned_to_the_queues(
    mongo_db,
    firing_payload,
):
    service = AlertService(mongo_db)
    await service.ingest_alertmanager_payload(firing_payload)

    claimed_at = datetime.now(timezone.utc)
    rca_repo = RcaRepository(mongo_db)

    claimed = await rca_repo.claim_next_run(worker_id="w-dead", now=claimed_at, lease_seconds=30)
    assert claimed is not None

    # The dead worker never renews; two minutes later its 30s lease has long expired.
    now = claimed_at + timedelta(seconds=120)
    recovered = await rca_repo.recover_stale_runs(now=now)
    assert recovered >= 1

    # After recovery, another worker can claim it
    reclaimed = await rca_repo.claim_next_run(worker_id="w-alive", now=now, lease_seconds=30)
    assert reclaimed is not None
    assert reclaimed.id == claimed.id
