from datetime import datetime, timezone
import json
from pathlib import Path
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from k8s_incident_agent.alerts.repository import AlertRepository
from k8s_incident_agent.alerts.service import AlertService
from k8s_incident_agent.apps.notification_worker import NotificationWorker
from k8s_incident_agent.apps.rca_worker import RcaWorker
from k8s_incident_agent.notifications.domain import NotificationPhase, NotificationState
from k8s_incident_agent.notifications.repository import NotificationRepository
from k8s_incident_agent.notifications.telegram import TelegramDeliveryReceipt
from k8s_incident_agent.platform_kernel.database import Base
from k8s_incident_agent.rca.domain import RcaState
from k8s_incident_agent.rca.evidence import EvidenceBundle, EvidenceItem
from k8s_incident_agent.rca.providers import FakeLlmProvider
from k8s_incident_agent.rca.repository import RcaRepository


class FakeTelegramBot:
    def __init__(self):
        self.deliveries = []
        self.edits = []

    async def send_message(self, chat_id: str, text: str, *args, **kwargs) -> TelegramDeliveryReceipt:
        msg_id = f"tg-msg-{len(self.deliveries) + 1}"
        self.deliveries.append({"chat_id": chat_id, "text": text, "id": msg_id, "kwargs": kwargs})
        return TelegramDeliveryReceipt(message_id=msg_id, status="SENT", error=None)

    async def edit_message(self, chat_id: str, message_id: str, text: str, *args, **kwargs) -> TelegramDeliveryReceipt:
        self.edits.append({"chat_id": chat_id, "message_id": message_id, "text": text, "kwargs": kwargs})
        return TelegramDeliveryReceipt(message_id=str(message_id), status="SENT", error=None)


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
def test_session_factory():
    async def _factory():
        engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        factory = async_sessionmaker(engine, expire_on_commit=False)
        return factory, engine

    return _factory


@pytest.fixture
async def session_factory(test_session_factory):
    factory, engine = await test_session_factory()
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


@pytest.fixture
def resolved_payload():
    path = Path(__file__).parent.parent / "fixtures" / "alertmanager" / "resolved.json"
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


@pytest.mark.asyncio
async def test_end_to_end_alert_to_rca_to_telegram(
    session_factory, firing_payload, resolved_payload, valid_llm_json
):
    """
    End-to-End Vertical Slice Test: Progressive Telegram Delivery
    1. Alert Ingestion (FIRING) -> DB alert_record + queued rca_run + queued INITIAL attempt
    2. Notification Worker -> Delivers INITIAL attempt -> Sends new message to Telegram
    3. RCA Worker -> Claims queued run -> Evidence collection -> LLM analysis -> RcaReport + queued ENRICHMENT attempt
    4. Notification Worker -> Delivers ENRICHMENT attempt -> Edits existing Telegram message
    5. Alert Ingestion (RESOLVED) -> Updates alert to RESOLVED + queued RESOLVED attempt
    6. Notification Worker -> Delivers RESOLVED attempt -> Edits existing Telegram message
    """
    telegram_bot = FakeTelegramBot()
    evidence_collector = MockEvidenceCollector()
    llm_provider = FakeLlmProvider(response_payload=valid_llm_json)

    # 1. Ingest FIRING alert from webhook payload
    async with session_factory() as session:
        alert_service = AlertService(session)
        resp = await alert_service.ingest_alertmanager_payload(firing_payload)
        assert resp.accepted == 1
        assert resp.duplicate == 0

    # 2. Notification Worker delivers INITIAL attempt
    notif_worker = NotificationWorker(
        session_factory=session_factory,
        telegram_client=telegram_bot,
    )
    initial_attempt = await notif_worker.process_next()
    assert initial_attempt is not None
    assert initial_attempt.state == NotificationState.SENT
    assert initial_attempt.phase == NotificationPhase.INITIAL
    assert len(telegram_bot.deliveries) == 1
    assert len(telegram_bot.edits) == 0
    assert "FIRING · HighErrorRate" in telegram_bot.deliveries[0]["text"]
    assert "AI đang phân tích nguyên nhân gốc" in telegram_bot.deliveries[0]["text"]

    # 3. RCA Worker claims and completes the run -> enqueues ENRICHMENT attempt
    rca_worker = RcaWorker(
        session_factory=session_factory,
        evidence_collector=evidence_collector,
        llm_provider=llm_provider,
    )
    completed_run = await rca_worker.process_next()
    assert completed_run is not None
    assert completed_run.state == RcaState.COMPLETED

    # 4. Notification Worker delivers ENRICHMENT attempt (edits initial message)
    enrich_attempt = await notif_worker.process_next()
    assert enrich_attempt is not None
    assert enrich_attempt.state == NotificationState.SENT
    assert enrich_attempt.phase == NotificationPhase.ENRICHMENT

    assert len(telegram_bot.deliveries) == 1  # Không gửi tin nhắn mới
    assert len(telegram_bot.edits) == 1       # Chỉnh sửa tin nhắn hiện có
    assert telegram_bot.edits[0]["message_id"] == "tg-msg-1"
    assert "Database connection pool exhaustion" in telegram_bot.edits[0]["text"]

    # 5. Ingest RESOLVED alert
    async with session_factory() as session:
        alert_service = AlertService(session)
        resp_resolved = await alert_service.ingest_alertmanager_payload(resolved_payload)
        assert resp_resolved.resolved == 1

    # 6. Notification Worker delivers RESOLVED attempt (edits message again)
    resolved_attempt = await notif_worker.process_next()
    assert resolved_attempt is not None
    assert resolved_attempt.state == NotificationState.SENT
    assert resolved_attempt.phase == NotificationPhase.RESOLVED

    assert len(telegram_bot.deliveries) == 1
    assert len(telegram_bot.edits) == 2
    assert telegram_bot.edits[1]["message_id"] == "tg-msg-1"
    assert "RESOLVED · HighErrorRate" in telegram_bot.edits[1]["text"]
    assert "Sự cố đã được khắc phục" in telegram_bot.edits[1]["text"]
