from datetime import datetime, timezone
import json
from pathlib import Path
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.alerts.repository import AlertRepository
from aiops_its.alerts.service import AlertService
from aiops_its.apps.notification_worker import NotificationWorker
from aiops_its.apps.rca_worker import RcaWorker
from aiops_its.notifications.domain import NotificationState
from aiops_its.notifications.repository import NotificationRepository
from aiops_its.notifications.telegram import TelegramDeliveryReceipt
from aiops_its.platform_kernel.database import Base
from aiops_its.rca.domain import RcaState
from aiops_its.rca.evidence import EvidenceBundle, EvidenceItem
from aiops_its.rca.providers import FakeLlmProvider
from aiops_its.rca.repository import RcaRepository


class FakeTelegramBot:
    def __init__(self):
        self.deliveries = []

    async def send_message(self, chat_id: str, text: str) -> TelegramDeliveryReceipt:
        msg_id = f"tg-msg-{len(self.deliveries) + 1}"
        self.deliveries.append({"chat_id": chat_id, "text": text, "id": msg_id})
        return TelegramDeliveryReceipt(message_id=msg_id, status="SENT", error=None)


class MockEvidenceCollector:
    async def collect(self, alert):
        return EvidenceBundle(
            alert_id=alert.id,
            window={"start": "2026-08-26T10:00:00Z", "end": "2026-08-26T10:10:00Z"},
            items=[
                EvidenceItem(
                    id="ev-metric-http_requests_5xx_rate",
                    type="METRIC",
                    query_template_id="http_requests_5xx_rate",
                    parameters={"service": alert.service},
                    time_range={"start": "2026-08-26T10:00:00Z", "end": "2026-08-26T10:10:00Z"},
                    checksum="chk-m1",
                    redacted_excerpt="rate(5xx) = 12.5 req/s (spike)",
                ),
                EvidenceItem(
                    id="ev-log-error_logs",
                    type="LOG",
                    query_template_id="error_logs",
                    parameters={"service": alert.service},
                    time_range={"start": "2026-08-26T10:00:00Z", "end": "2026-08-26T10:10:00Z"},
                    checksum="chk-l1",
                    redacted_excerpt="DBConnectionPoolTimeout: timeout waiting for connection [REDACTED]",
                ),
            ],
            unavailable_sources=[],
        )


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


@pytest.fixture
def valid_llm_json():
    path = Path(__file__).parent.parent / "fixtures" / "llm" / "valid_rca.json"
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


@pytest.fixture
def firing_payload():
    path = Path(__file__).parent.parent / "fixtures" / "alertmanager" / "firing.json"
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


@pytest.mark.asyncio
async def test_end_to_end_alert_to_rca_to_telegram(test_session_factory, firing_payload, valid_llm_json):
    """
    End-to-End Vertical Slice Test:
    1. Alert Ingestion (Alertmanager webhook) -> DB alert_record + queued rca_run
    2. RCA Worker -> Claims queued run -> Context collection -> LLM analysis -> RcaReport + pending notification
    3. Notification Worker -> Claims pending attempt -> Formats message -> Sends to Telegram
    """
    telegram_bot = FakeTelegramBot()
    evidence_collector = MockEvidenceCollector()
    llm_provider = FakeLlmProvider(response_payload=valid_llm_json)

    # 1. Ingest alert from webhook payload
    async with test_session_factory() as session:
        alert_service = AlertService(session)
        resp = await alert_service.ingest_alertmanager_payload(firing_payload)
        assert resp.accepted == 1
        assert resp.duplicate == 0

    rca_worker = RcaWorker(
        session_factory=test_session_factory,
        evidence_collector=evidence_collector,
        llm_provider=llm_provider,
    )
    await rca_worker.process_next()

    # Verify RCA is COMPLETED in DB
    async with test_session_factory() as session:
        alert_repo = AlertRepository(session)
        rca_repo = RcaRepository(session)

        alerts, _, _ = await alert_repo.list_alerts()
        assert len(alerts) == 1
        alert = alerts[0]

        run = await rca_repo.get_latest_run_for_alert(alert.id)
        assert run is not None
        assert run.state == RcaState.COMPLETED
        assert run.report is not None
        assert len(run.report.root_causes) == 1
        assert run.report.root_causes[0]["title"] == "Database connection pool exhaustion"

    notif_worker = NotificationWorker(
        session_factory=test_session_factory,
        telegram_client=telegram_bot,
    )
    await notif_worker.process_next()

    # Verify Telegram message delivery
    assert len(telegram_bot.deliveries) == 1
    delivery = telegram_bot.deliveries[0]
    assert "FIRING — HighErrorRate" in delivery["text"]
    assert "Database connection pool exhaustion" in delivery["text"]
    assert f"/alerts/{alert.id}" in delivery["text"]

    # Verify notification attempt state in DB
    async with test_session_factory() as session:
        notif_repo = NotificationRepository(session)
        attempt = await notif_repo.get_by_alert_id(alert.id)
        assert attempt is not None
        assert attempt.state == NotificationState.SENT
        assert attempt.provider_message_id == "tg-msg-1"
