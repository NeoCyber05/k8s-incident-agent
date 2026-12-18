"""Cross-channel E2E tests for chat sessions, Telegram routing, and lifecycle maintenance.

Covers:
1. Cross-channel collaboration: Alert -> Incident -> Telegram notification -> Web chat -> Telegram reply -> Order & Audit -> Recovery & Auto-close.
2. Session storm and independent incident deduplication / refire behavior.
3. Archive, reactivation, title provider fallback, and event stream reconnect.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from k8s_incident_agent.agent.chat.schemas import ChatEventEnvelope
from k8s_incident_agent.alerts.domain import AlertRecord, AlertStatus
from k8s_incident_agent.chat_sessions.domain import (
    ActorSource,
    BindingKind,
    ChatActor,
    ChatMessage,
    ChatRunState,
    IncidentStatus,
    MessageRole,
    ScopeType,
    SessionKind,
    SessionScope,
    SessionStatus,
    TitleSource,
    TitleState,
)
from k8s_incident_agent.chat_sessions.persistence import (
    ChatChannelBindingModel,
    ChatMessageModel,
    ChatSessionEventModel,
    ChatSessionModel,
    IncidentCaseModel,
)
from k8s_incident_agent.chat_sessions.repository import (
    IncidentRepository,
    SessionClosedError,
    SessionRepository,
)
from k8s_incident_agent.chat_sessions.service import PreparedChatRun, SessionChatService
from k8s_incident_agent.chat_sessions.worker import ChatSessionMaintenanceWorker, fallback_title
from k8s_incident_agent.notifications.telegram import TelegramDeliveryReceipt
from k8s_incident_agent.platform_kernel.database import Base
from k8s_incident_agent.telegram_chat.repository import TelegramChatRepository
from k8s_incident_agent.telegram_chat.schemas import TelegramInboundUpdate, TelegramUpdateState
from k8s_incident_agent.telegram_chat.worker import TelegramChatWorker

import k8s_incident_agent.actions.models  # noqa: F401
import k8s_incident_agent.telegram_chat.action_models  # noqa: F401


class FakeTelegramClient:
    def __init__(self):
        self.sent: list[dict[str, Any]] = []
        self.edited: list[dict[str, Any]] = []
        self.answered_callbacks: list[dict[str, Any]] = []
        self._counter = 200

    async def send_message(self, chat_id: str, text: str, *args, **kwargs) -> TelegramDeliveryReceipt:
        self._counter += 1
        msg_id = str(self._counter)
        self.sent.append({"id": msg_id, "chat_id": chat_id, "text": text, "kwargs": kwargs})
        return TelegramDeliveryReceipt(message_id=msg_id, status="SENT")

    async def edit_message(self, chat_id: str, message_id: str, text: str, *args, **kwargs) -> TelegramDeliveryReceipt:
        self.edited.append({"id": message_id, "chat_id": chat_id, "text": text, "kwargs": kwargs})
        return TelegramDeliveryReceipt(message_id=message_id, status="SENT")

    async def answer_callback_query(self, callback_query_id: str, text: str | None = None, *args, **kwargs) -> dict[str, Any]:
        self.answered_callbacks.append({"id": callback_query_id, "text": text, "kwargs": kwargs})
        return {"ok": True}


class DeterministicChatService:
    """Chat service test double that accurately writes public timeline events and completes runs."""

    def __init__(self, session_factory: async_sessionmaker, now_fn=None):
        self.session_factory = session_factory
        self.now_fn = now_fn or (lambda: datetime.now(timezone.utc))

    async def prepare(self, session_id: str, actor: ChatActor, message: str) -> PreparedChatRun:
        now = self.now_fn()
        async with self.session_factory() as db:
            repo = SessionRepository(db)
            session = await repo.require_writable(session_id, actor)
            claim = await repo.claim_run(session_id, actor.actor_id, now, 300)
            user_msg = await repo.add_user_message(
                session, claim.run.id, actor, message, now
            )
            await db.commit()

        return PreparedChatRun(
            session=session,
            run=claim.run,
            actor=actor,
            message=message,
            history=[],
            user_message=user_msg,
            context=None,  # type: ignore
        )

    async def events(self, prepared: PreparedChatRun):
        async with self.session_factory() as db:
            repo = SessionRepository(db)
            # Write assistant message and public timeline events
            now = self.now_fn()
            run_id = prepared.run.id

            e1 = await repo.append_event(
                session_id=prepared.session.id,
                run_id=run_id,
                event_type="agent_message",
                payload={"content": f"Đang điều tra cho '{prepared.message}'"},
                actor_source=ActorSource.AGENT,
                actor_id="agent:aiops",
                now=now,
            )
            yield ChatEventEnvelope(
                run_id=run_id,
                sequence=e1.sequence,
                timestamp=e1.created_at,
                type=e1.event_type,
                payload=e1.payload,
            )

            e2 = await repo.append_event(
                session_id=prepared.session.id,
                run_id=run_id,
                event_type="answer_delta",
                payload={"content": f"Đã kiểm tra hệ thống: phản hồi cho {prepared.actor.source.value}"},
                actor_source=ActorSource.AGENT,
                actor_id="agent:aiops",
                now=now,
            )
            yield ChatEventEnvelope(
                run_id=run_id,
                sequence=e2.sequence,
                timestamp=e2.created_at,
                type=e2.event_type,
                payload=e2.payload,
            )

            await repo.append_message(
                ChatMessage(
                    id=str(uuid4()),
                    session_id=prepared.session.id,
                    run_id=run_id,
                    role=MessageRole.ASSISTANT,
                    actor_source=ActorSource.AGENT,
                    actor_id="agent:aiops",
                    actor_display_name="AIOps Assistant",
                    content=f"Đã kiểm tra hệ thống: phản hồi cho {prepared.actor.source.value}",
                    created_at=now,
                )
            )

            if prepared.session.kind is SessionKind.ADHOC:
                sess_model = await db.get(ChatSessionModel, prepared.session.id)
                if sess_model is not None:
                    sess_model.archive_after = now + timedelta(hours=24)
                    if sess_model.title_state == TitleState.NOT_REQUIRED.value:
                        sess_model.title_state = TitleState.PENDING.value
                        sess_model.title_available_at = now

            await repo.finish_run(
                run_id=run_id,
                claim_token=prepared.run.claim_token,
                state=ChatRunState.COMPLETED,
                now=now,
            )
            await db.commit()


@pytest.fixture
async def session_factory():
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    await engine.dispose()


@pytest.mark.asyncio
async def test_e2e_cross_channel_collaboration_and_lifecycle(session_factory):
    """Scenario 1: Full cross-channel incident workflow from alert to closed audit."""
    now = datetime(2026, 9, 15, 10, 0, 0, tzinfo=timezone.utc)
    telegram_client = FakeTelegramClient()
    chat_service = DeterministicChatService(session_factory)
    tg_worker = TelegramChatWorker(
        session_factory=session_factory,
        telegram_client=telegram_client,
        chat_service=chat_service,
    )

    # 1. Ingest 2 alerts attached to same incident
    async with session_factory() as db:
        inc_repo = IncidentRepository(db)
        sess_repo = SessionRepository(db)

        alert1 = AlertRecord.raise_alert(
            fingerprint="fp-cross-1",
            alert_name="HighLatency",
            service="hotel-reservation",
            environment="production",
            severity="critical",
            starts_at=now,
        )
        att1 = await inc_repo.attach_alert(
            alert=alert1,
            correlation_key="inc-hotel-42",
            title="hotel-reservation · HighLatency",
            now=now,
        )
        sess = att1.session

        alert2 = AlertRecord.raise_alert(
            fingerprint="fp-cross-2",
            alert_name="Error500Spike",
            service="hotel-reservation",
            environment="production",
            severity="critical",
            starts_at=now + timedelta(seconds=1),
        )
        att2 = await inc_repo.attach_alert(
            alert=alert2,
            correlation_key="inc-hotel-42",
            title="hotel-reservation · HighLatency",
            now=now + timedelta(seconds=1),
        )
        assert att1.incident.id == att2.incident.id
        incident_id = att1.incident.id
        session_id = sess.id

        # 2. Bind Telegram alert notification message
        await sess_repo.add_binding(
            session_id=session_id,
            chat_id="2001",
            message_id="101",
            kind=BindingKind.ALERT_NOTIFICATION,
            notification_thread_id=None,
            now=now,
        )
        await db.commit()

    # 3. Web operator sends message
    web_actor = ChatActor(source=ActorSource.WEB, actor_id="web-operator-1", display_name="Operator")
    prep_web = await chat_service.prepare(session_id, web_actor, "Kiểm tra log của hotel-reservation")
    web_events = [e async for e in chat_service.events(prep_web)]
    assert len(web_events) >= 2

    # 4. Telegram user replies to notification message 101
    tg_update = TelegramInboundUpdate(
        update_id=1,
        message_id=501,
        chat_id=2001,
        user_id=3001,
        username="telegram_dev",
        text="Tình hình thế nào rồi bot?",
        reply_to_message_id=101,
    )
    async with session_factory() as db:
        tg_repo = TelegramChatRepository(db)
        await tg_repo.enqueue(tg_update)
        await db.commit()

    processed = await tg_worker.process_next()
    assert processed is not None
    assert len(telegram_client.sent) >= 1

    # 5. Verify event ordering: Web user first, then Telegram user
    async with session_factory() as db:
        sess_repo = SessionRepository(db)
        history = await sess_repo.load_history(session_id, limit=20)
        events = await sess_repo.list_events(session_id)

        raw_msgs = (await db.scalars(
            select(ChatMessageModel)
            .where(ChatMessageModel.session_id == session_id)
            .order_by(ChatMessageModel.created_at.asc(), ChatMessageModel.id.asc())
        )).all()
        assert len(raw_msgs) == 4  # (Web user, AI), (Telegram user, AI)
        assert raw_msgs[0].role == MessageRole.USER.value
        assert raw_msgs[0].actor_source == ActorSource.WEB.value
        assert raw_msgs[2].role == MessageRole.USER.value
        assert raw_msgs[2].actor_source == ActorSource.TELEGRAM.value

        # Event sequence strictly monotonic
        sequences = [e.sequence for e in events]
        assert sequences == sorted(sequences)
        assert len(sequences) == len(set(sequences))

    # 6. Resolve both alerts -> RECOVERY_PENDING with close_after
    async with session_factory() as db:
        inc_repo = IncidentRepository(db)
        resolved_time = now + timedelta(minutes=5)
        await inc_repo.mark_alert_resolved(alert1.id, resolved_time, grace_seconds=600)
        await inc_repo.mark_alert_resolved(alert2.id, resolved_time, grace_seconds=600)
        inc = await inc_repo.get(incident_id)
        assert inc.status == IncidentStatus.RECOVERY_PENDING
        assert inc.close_after is not None
        await db.commit()

    # 7. Advance clock past grace period and run maintenance
    future_close_time = resolved_time + timedelta(seconds=605)
    maintenance_worker = ChatSessionMaintenanceWorker(
        session_factory=session_factory,
        title_provider=None,  # Not needed for incident closure
        now_fn=lambda: future_close_time,
    )
    result = await maintenance_worker.process_once()
    assert result.closed == 1

    # 8. Assert incident and session are CLOSED; new writes rejected with SESSION_CLOSED
    async with session_factory() as db:
        inc_repo = IncidentRepository(db)
        sess_repo = SessionRepository(db)
        inc = await inc_repo.get(incident_id)
        sess = await sess_repo.get(session_id)
        assert inc.status == IncidentStatus.CLOSED
        assert sess.status == SessionStatus.CLOSED

    # Web write rejected
    with pytest.raises(SessionClosedError):
        await chat_service.prepare(session_id, web_actor, "Gửi tin nhắn sau khi đóng")

    # Telegram reply to closed session rejected gracefully with notice
    tg_update_closed = TelegramInboundUpdate(
        update_id=2,
        message_id=502,
        chat_id=2001,
        user_id=3001,
        text="Vẫn muốn hỏi tiếp",
        reply_to_message_id=101,
    )
    async with session_factory() as db:
        tg_repo = TelegramChatRepository(db)
        await tg_repo.enqueue(tg_update_closed)
        await db.commit()

    processed_closed = await tg_worker.process_next()
    assert processed_closed is not None
    # Worker sends notice that session is closed
    assert any("đã kết thúc" in str(s["text"]).lower() or "closed" in str(s["text"]).lower() for s in telegram_client.sent)

    # 9. Audit trail remains intact and queryable
    async with session_factory() as db:
        sess_repo = SessionRepository(db)
        final_history = await sess_repo.load_history(session_id, limit=50)
        final_events = await sess_repo.list_events(session_id)
        assert len(final_history) == 4
        assert len(final_events) >= 4


@pytest.mark.asyncio
async def test_session_storm_and_independent_incidents(session_factory):
    """Scenario 2: Alert storm deduplication, independent incident isolation, and refire handling."""
    now = datetime(2026, 9, 15, 11, 0, 0, tzinfo=timezone.utc)

    # A. 20 identical correlation alerts produce exactly 1 incident and 1 session
    async with session_factory() as db:
        inc_repo = IncidentRepository(db)
        sess_repo = SessionRepository(db)
        incident_ids = set()
        session_ids = set()

        for i in range(20):
            al = AlertRecord.raise_alert(
                fingerprint=f"fp-storm-{i}",
                alert_name="MemoryLeak",
                service="hotel-reservation",
                environment="production",
                severity="critical",
                starts_at=now,
            )
            att = await inc_repo.attach_alert(
                alert=al,
                correlation_key="inc-storm-single",
                title="hotel-reservation · MemoryLeak",
                now=now,
            )
            s = att.session
            incident_ids.add(att.incident.id)
            session_ids.add(s.id)

        assert len(incident_ids) == 1
        assert len(session_ids) == 1
        storm_incident_id = incident_ids.pop()
        storm_session_id = session_ids.pop()
        await db.commit()

    # B. Two different services produce 2 independent incidents and sessions
    async with session_factory() as db:
        inc_repo = IncidentRepository(db)
        sess_repo = SessionRepository(db)

        al_a = AlertRecord.raise_alert(
            fingerprint="fp-svc-a",
            alert_name="ErrorRate",
            service="order-service",
            environment="production",
            severity="critical",
            starts_at=now,
        )
        att_a = await inc_repo.attach_alert(
            alert=al_a,
            correlation_key="inc-order",
            title="order-service · ErrorRate",
            now=now,
        )
        sess_a = att_a.session

        al_b = AlertRecord.raise_alert(
            fingerprint="fp-svc-b",
            alert_name="ErrorRate",
            service="payment-service",
            environment="production",
            severity="critical",
            starts_at=now,
        )
        att_b = await inc_repo.attach_alert(
            alert=al_b,
            correlation_key="inc-payment",
            title="payment-service · ErrorRate",
            now=now,
        )
        sess_b = att_b.session

        assert att_a.incident.id != att_b.incident.id
        assert sess_a.id != sess_b.id
        await db.commit()

    # C. Refire within grace period reopens the same incident
    async with session_factory() as db:
        inc_repo = IncidentRepository(db)
        sess_repo = SessionRepository(db)

        # Mark resolved
        await inc_repo.mark_alert_resolved(f"fp-storm-0", now + timedelta(minutes=1), grace_seconds=600)
        inc = await inc_repo.get(storm_incident_id)
        # Refire alert
        refire_alert = AlertRecord.raise_alert(
            fingerprint="fp-storm-0",
            alert_name="MemoryLeak",
            service="hotel-reservation",
            environment="production",
            severity="critical",
            starts_at=now + timedelta(minutes=2),
        )
        att_reopen = await inc_repo.attach_alert(
            alert=refire_alert,
            correlation_key="inc-storm-single",
            title="hotel-reservation · MemoryLeak",
            now=now + timedelta(minutes=2),
        )
        assert att_reopen.incident.id == storm_incident_id
        assert att_reopen.incident.status == IncidentStatus.OPEN
        await db.commit()

    # D. Refire after closure creates a NEW incident and session
    # First close storm incident
    async with session_factory() as db:
        inc_model = await db.get(IncidentCaseModel, storm_incident_id)
        assert inc_model is not None
        inc_model.status = IncidentStatus.CLOSED.value
        inc_model.closed_at = now + timedelta(minutes=10)
        sess_repo = SessionRepository(db)
        await sess_repo.close(storm_session_id, now + timedelta(minutes=10))
        await db.commit()

    # Refire after close
    async with session_factory() as db:
        inc_repo = IncidentRepository(db)
        sess_repo = SessionRepository(db)
        new_firing = AlertRecord.raise_alert(
            fingerprint="fp-storm-0",
            alert_name="MemoryLeak",
            service="hotel-reservation",
            environment="production",
            severity="critical",
            starts_at=now + timedelta(hours=1),
        )
        att_new = await inc_repo.attach_alert(
            alert=new_firing,
            correlation_key="inc-storm-single",
            title="hotel-reservation · MemoryLeak",
            now=now + timedelta(hours=1),
        )
        sess_new = att_new.session

        assert att_new.incident.id != storm_incident_id
        assert sess_new.id != storm_session_id
        await db.commit()


@pytest.mark.asyncio
async def test_archive_reactivation_fallback_and_reconnect(session_factory):
    """Scenario 3: Ad-hoc archive, automatic reactivation, title fallback, and SSE reconnect."""
    now = datetime(2026, 9, 15, 12, 0, 0, tzinfo=timezone.utc)
    clock = [now]
    chat_service = DeterministicChatService(session_factory, now_fn=lambda: clock[0])
    actor = ChatActor(source=ActorSource.WEB, actor_id="analyst-1", display_name="Analyst")

    # 1. Create ad-hoc session and have a conversation
    async with session_factory() as db:
        sess_repo = SessionRepository(db)
        session = await sess_repo.create_adhoc(
            actor_id=actor.actor_id,
            scope=SessionScope(type=ScopeType.SYSTEM),
            now=now,
            source=ActorSource.WEB,
        )
        session_id = session.id
        await db.commit()

    prep1 = await chat_service.prepare(session_id, actor, "Điều tra tình trạng CPU của toàn bộ cụm")
    _ = [e async for e in chat_service.events(prep1)]

    # 2. Advance time 25 hours, run maintenance worker -> archives ad-hoc session
    future = now + timedelta(hours=25)
    clock[0] = future
    maintenance_worker = ChatSessionMaintenanceWorker(
        session_factory=session_factory,
        title_provider=None,
        now_fn=lambda: future,
    )
    res = await maintenance_worker.process_once()
    assert res.archived == 1

    async with session_factory() as db:
        sess_repo = SessionRepository(db)
        sess = await sess_repo.get(session_id)
        assert sess.status == SessionStatus.ARCHIVED

    # 3. User sends new message -> session automatically reactivates
    prep2 = await chat_service.prepare(session_id, actor, "Tiếp tục kiểm tra pod rò rỉ bộ nhớ")
    _ = [e async for e in chat_service.events(prep2)]

    async with session_factory() as db:
        sess_repo = SessionRepository(db)
        sess_reactivated = await sess_repo.get(session_id)
        assert sess_reactivated.status == SessionStatus.ACTIVE
        # Complete history is retained
        history = await sess_repo.load_history(session_id, limit=10)
        assert len(history) == 4

    # 4. Title provider failure -> retry and deterministic fallback title
    long_first_user = "Phân tích log và chỉ số hiệu năng cụm k8s cho dịch vụ đặt phòng khách sạn khi có tải cao bất thường"
    assert len(long_first_user) > 80
    fb_title = fallback_title(long_first_user)
    assert len(fb_title) <= 80
    assert fb_title.endswith("…")

    # Reset title_state to PENDING to explicitly test retry & fallback mechanics in worker
    async with session_factory() as db:
        s_db = await db.get(ChatSessionModel, session_id)
        assert s_db is not None
        s_db.title_state = "PENDING"
        s_db.title_attempt = 0
        s_db.title_due_at = future
        s_db.claim_token = None
        s_db.lease_expires_at = None
        await db.commit()

    # Test title retry & fallback mechanics in worker
    class FailingTitleProvider:
        async def generate(self, u: str, a: str) -> str:
            raise RuntimeError("LLM rate limit / timeout")

    title_worker = ChatSessionMaintenanceWorker(
        session_factory=session_factory,
        title_provider=FailingTitleProvider(),
        max_title_attempts=2,
        title_retry_seconds=10,
        now_fn=lambda: future,
    )
    # Attempt 1: marks retrying
    await title_worker._generate_due_titles(future)
    async with session_factory() as db:
        s_db = await db.get(ChatSessionModel, session_id)
        assert s_db.title_state == "RETRYING"
        assert s_db.title_attempt == 1

    # Attempt 2 (>= max_attempts): falls back to fallback_title and marks FAILED
    future_retry = future + timedelta(seconds=15)
    title_worker.now = lambda: future_retry
    await title_worker._generate_due_titles(future_retry)
    async with session_factory() as db:
        s_db = await db.get(ChatSessionModel, session_id)
        assert s_db.title_state == "FAILED"
        assert s_db.title_source == "FALLBACK"
        assert s_db.title == fallback_title("Điều tra tình trạng CPU của toàn bộ cụm")

    # 5. SSE stream reconnect with after=<sequence>
    async with session_factory() as db:
        sess_repo = SessionRepository(db)
        all_events = await sess_repo.list_events(session_id)
        assert len(all_events) >= 4

        # Reconnect requesting events after sequence 2
        events_after_2 = await sess_repo.list_events(session_id, after_sequence=2)
        assert all(e.sequence > 2 for e in events_after_2)
        assert [e.sequence for e in events_after_2] == [e.sequence for e in all_events if e.sequence > 2]
