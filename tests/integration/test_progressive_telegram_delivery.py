from datetime import datetime, timezone
from typing import Optional
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.alerts.domain import AlertRecord
from aiops_its.alerts.repository import AlertRepository
from aiops_its.alerts.service import AlertService
from aiops_its.notifications.domain import (
    NotificationAttempt,
    NotificationChannel,
    NotificationPhase,
    NotificationState,
    NotificationThread,
)
from aiops_its.notifications.repository import NotificationRepository
from aiops_its.notifications.service import NotificationService
from aiops_its.notifications.telegram import TelegramDeliveryReceipt
from aiops_its.platform_kernel.database import Base
from aiops_its.rca.domain import RcaReport, RcaRun, RcaState
from aiops_its.rca.repository import RcaRepository


class FakeTelegramClient:
    def __init__(self):
        self.sent_messages = []
        self.edited_messages = []
        self._msg_counter = 0

    async def send_message(self, chat_id: str, text: str, *args, **kwargs) -> TelegramDeliveryReceipt:
        self._msg_counter += 1
        msg_id = f"tg-msg-{self._msg_counter}"
        self.sent_messages.append({"chat_id": chat_id, "text": text, "id": msg_id, "kwargs": kwargs})
        return TelegramDeliveryReceipt(message_id=msg_id, status="SENT")

    async def edit_message(self, chat_id: str, message_id: str, text: str, *args, **kwargs) -> TelegramDeliveryReceipt:
        self.edited_messages.append({"chat_id": chat_id, "message_id": message_id, "text": text, "kwargs": kwargs})
        return TelegramDeliveryReceipt(message_id=str(message_id), status="SENT")


class NotModifiedTelegramClient(FakeTelegramClient):
    async def edit_message(self, chat_id: str, message_id: str, text: str, *args, **kwargs) -> TelegramDeliveryReceipt:
        # Giả lập phản hồi khi nội dung không đổi (đã được TelegramClient coi là SENT)
        self.edited_messages.append({"chat_id": chat_id, "message_id": message_id, "text": text, "kwargs": kwargs})
        return TelegramDeliveryReceipt(message_id=str(message_id), status="SENT")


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


async def _seed_alert_and_run(
    session_factory,
    alert_id="alert-prog-1",
    run_id="run-prog-1",
    fingerprint="fp-prog-1",
    status="firing",
    rca_completed=False,
):
    async with session_factory() as session:
        alert = AlertRecord.raise_alert(
            fingerprint=fingerprint,
            alert_name="HighLatency",
            service="order-api",
            environment="production",
            severity="critical",
            starts_at=datetime.now(timezone.utc),
        )
        alert.id = alert_id
        if status == "resolved":
            alert.apply_resolved(datetime.now(timezone.utc))
        await AlertRepository(session).save(alert)

        run = RcaRun.create(alert_id=alert_id, analysis_version=1)
        run.id = run_id
        if rca_completed:
            run.transition_to(RcaState.COMPLETED)
            report = RcaReport(
                id=f"rep-{run_id}",
                run_id=run_id,
                summary="Downstream payment gateway timeout",
                root_causes=[
                    {
                        "rank": 1,
                        "title": "Gateway timeout",
                        "explanation": "Timeout calling vendor",
                        "confidence": 0.9,
                        "evidence_ids": ["ev-1"],
                    }
                ],
                suggested_actions=[
                    {
                        "priority": 1,
                        "action": "Enable fallback payment provider",
                        "reason": "Bypass vendor outage",
                        "risk": "LOW",
                    }
                ],
                missing_data=[],
                overall_confidence=0.9,
            )
            await RcaRepository(session).save_report(report)
        await RcaRepository(session).save_run(run)
        await session.commit()
    return alert_id, run_id


@pytest.mark.asyncio
async def test_initial_delivery_sends_message_and_creates_thread(test_session_factory):
    alert_id, run_id = await _seed_alert_and_run(test_session_factory, rca_completed=False)
    tg_client = FakeTelegramClient()
    service = NotificationService(session_factory=test_session_factory, telegram_client=tg_client)

    async with test_session_factory() as session:
        notif_repo = NotificationRepository(session)
        attempt = NotificationAttempt.create(
            channel=NotificationChannel.TELEGRAM,
            alert_id=alert_id,
            run_id=run_id,
            phase=NotificationPhase.INITIAL,
        )
        await notif_repo.save(attempt)
        await session.commit()
        attempt_id = attempt.id

    result = await service.deliver_attempt(attempt_id)
    assert result is not None
    assert result.state == NotificationState.SENT
    assert result.provider_message_id == "tg-msg-1"

    assert len(tg_client.sent_messages) == 1
    assert "RCA in progress" in tg_client.sent_messages[0]["text"]
    assert len(tg_client.edited_messages) == 0

    # Kiểm tra NotificationThread được lưu chính xác trong database
    async with test_session_factory() as session:
        notif_repo = NotificationRepository(session)
        thread = await notif_repo.get_thread(run_id=run_id, channel=NotificationChannel.TELEGRAM)
        assert thread is not None
        assert thread.provider_message_id == "tg-msg-1"
        assert thread.current_phase == NotificationPhase.INITIAL
        assert thread.content_checksum is not None


@pytest.mark.asyncio
async def test_enrichment_delivery_edits_existing_message_and_updates_thread(test_session_factory):
    alert_id, run_id = await _seed_alert_and_run(test_session_factory, rca_completed=True)
    tg_client = FakeTelegramClient()
    service = NotificationService(session_factory=test_session_factory, telegram_client=tg_client)

    # Đã có thread từ phase INITIAL
    async with test_session_factory() as session:
        notif_repo = NotificationRepository(session)
        thread = NotificationThread(
            id="th-existing-1",
            alert_id=alert_id,
            run_id=run_id,
            channel=NotificationChannel.TELEGRAM,
            chat_id="chat-1",
            provider_message_id="tg-msg-initial",
            current_phase=NotificationPhase.INITIAL,
            content_checksum="chk-init",
        )
        await notif_repo.save_thread(thread)

        attempt = NotificationAttempt.create(
            channel=NotificationChannel.TELEGRAM,
            alert_id=alert_id,
            run_id=run_id,
            phase=NotificationPhase.ENRICHMENT,
        )
        await notif_repo.save(attempt)
        await session.commit()
        attempt_id = attempt.id

    result = await service.deliver_attempt(attempt_id)
    assert result is not None
    assert result.state == NotificationState.SENT
    assert result.provider_message_id == "tg-msg-initial"

    # Phải gọi edit_message thay vì send_message
    assert len(tg_client.sent_messages) == 0
    assert len(tg_client.edited_messages) == 1
    assert tg_client.edited_messages[0]["message_id"] == "tg-msg-initial"
    assert "Gateway timeout (90%)" in tg_client.edited_messages[0]["text"]

    # Thread được cập nhật phase ENRICHMENT
    async with test_session_factory() as session:
        notif_repo = NotificationRepository(session)
        updated_thread = await notif_repo.get_thread(run_id=run_id, channel=NotificationChannel.TELEGRAM)
        assert updated_thread is not None
        assert updated_thread.provider_message_id == "tg-msg-initial"
        assert updated_thread.current_phase == NotificationPhase.ENRICHMENT


@pytest.mark.asyncio
async def test_resolved_delivery_edits_existing_message_and_updates_thread(test_session_factory):
    alert_id, run_id = await _seed_alert_and_run(test_session_factory, status="resolved", rca_completed=True)
    tg_client = FakeTelegramClient()
    service = NotificationService(session_factory=test_session_factory, telegram_client=tg_client)

    # Đã có thread từ ENRICHMENT
    async with test_session_factory() as session:
        notif_repo = NotificationRepository(session)
        thread = NotificationThread(
            id="th-existing-2",
            alert_id=alert_id,
            run_id=run_id,
            channel=NotificationChannel.TELEGRAM,
            chat_id="chat-1",
            provider_message_id="tg-msg-enrich",
            current_phase=NotificationPhase.ENRICHMENT,
            content_checksum="chk-enrich",
        )
        await notif_repo.save_thread(thread)

        attempt = NotificationAttempt.create(
            channel=NotificationChannel.TELEGRAM,
            alert_id=alert_id,
            run_id=run_id,
            phase=NotificationPhase.RESOLVED,
        )
        await notif_repo.save(attempt)
        await session.commit()
        attempt_id = attempt.id

    result = await service.deliver_attempt(attempt_id)
    assert result is not None
    assert result.state == NotificationState.SENT

    assert len(tg_client.sent_messages) == 0
    assert len(tg_client.edited_messages) == 1
    assert tg_client.edited_messages[0]["message_id"] == "tg-msg-enrich"
    assert "RESOLVED — HighLatency" in tg_client.edited_messages[0]["text"]
    assert "Incident resolved" in tg_client.edited_messages[0]["text"]

    async with test_session_factory() as session:
        notif_repo = NotificationRepository(session)
        updated_thread = await notif_repo.get_thread(run_id=run_id, channel=NotificationChannel.TELEGRAM)
        assert updated_thread is not None
        assert updated_thread.current_phase == NotificationPhase.RESOLVED


@pytest.mark.asyncio
async def test_supersede_pending_attempts_does_not_affect_sending(test_session_factory):
    alert_id, run_id = await _seed_alert_and_run(test_session_factory)

    async with test_session_factory() as session:
        repo = NotificationRepository(session)

        # Attempt 1: PENDING INITIAL -> Should be superseded
        att1 = NotificationAttempt.create(
            channel=NotificationChannel.TELEGRAM,
            alert_id=alert_id,
            run_id=run_id,
            phase=NotificationPhase.INITIAL,
            source_revision=1,
            template_version="v1",
        )
        att1.id = "att-pending-init"
        await repo.save(att1)

        # Attempt 2: RETRYING ENRICHMENT -> Should be superseded
        att2 = NotificationAttempt.create(
            channel=NotificationChannel.TELEGRAM,
            alert_id=alert_id,
            run_id=run_id,
            phase=NotificationPhase.ENRICHMENT,
            source_revision=1,
            template_version="v1",
        )
        att2.id = "att-retrying-enrich"
        att2.state = NotificationState.RETRYING
        await repo.save(att2)

        # Attempt 3: SENDING INITIAL -> MUST NOT be superseded (worker claim lease active)
        att3 = NotificationAttempt.create(
            channel=NotificationChannel.TELEGRAM,
            alert_id=alert_id,
            run_id=run_id,
            phase=NotificationPhase.INITIAL,
            source_revision=2,
            template_version="v1",
        )
        att3.id = "att-sending-init"
        att3.state = NotificationState.SENDING
        att3.claim_token = "claim-token-active"
        await repo.save(att3)

        await session.commit()

        # Thực hiện supersession trước phase RESOLVED
        count = await repo.supersede_pending_attempts(
            run_id=run_id,
            channel=NotificationChannel.TELEGRAM,
            before_phase=NotificationPhase.RESOLVED,
        )
        await session.commit()
        assert count == 2

        # Kiểm tra lại state
        saved1 = await repo.get_by_id("att-pending-init")
        saved2 = await repo.get_by_id("att-retrying-enrich")
        saved3 = await repo.get_by_id("att-sending-init")

        assert saved1.state == NotificationState.SUPERSEDED
        assert saved2.state == NotificationState.SUPERSEDED
        assert saved3.state == NotificationState.SENDING


@pytest.mark.asyncio
async def test_enrichment_fallback_without_thread_sends_new_message(test_session_factory):
    alert_id, run_id = await _seed_alert_and_run(test_session_factory, rca_completed=True)
    tg_client = FakeTelegramClient()
    service = NotificationService(session_factory=test_session_factory, telegram_client=tg_client)

    # Không tạo thread trước
    async with test_session_factory() as session:
        notif_repo = NotificationRepository(session)
        attempt = NotificationAttempt.create(
            channel=NotificationChannel.TELEGRAM,
            alert_id=alert_id,
            run_id=run_id,
            phase=NotificationPhase.ENRICHMENT,
        )
        await notif_repo.save(attempt)
        await session.commit()
        attempt_id = attempt.id

    result = await service.deliver_attempt(attempt_id)
    assert result is not None
    assert result.state == NotificationState.SENT
    assert result.provider_message_id == "tg-msg-1"

    # Fallback gửi mới vì không có thread
    assert len(tg_client.sent_messages) == 1
    assert len(tg_client.edited_messages) == 0
    assert "Gateway timeout (90%)" in tg_client.sent_messages[0]["text"]

    # Thread mới được tạo
    async with test_session_factory() as session:
        notif_repo = NotificationRepository(session)
        thread = await notif_repo.get_thread(run_id=run_id, channel=NotificationChannel.TELEGRAM)
        assert thread is not None
        assert thread.provider_message_id == "tg-msg-1"
        assert thread.current_phase == NotificationPhase.ENRICHMENT
