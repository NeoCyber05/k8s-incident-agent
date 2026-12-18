from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

import pytest
from tests.mongo_seed import seed, flush
from k8s_incident_agent.platform_kernel.mongo import commit_unit

from k8s_incident_agent.agent.chat.schemas import ChatEventEnvelope
from k8s_incident_agent.chat_sessions.domain import (
    ActorSource,
    BindingKind,
    ChatActor,
    IncidentCase,
    IncidentStatus,
    ScopeType,
    SessionKind,
    SessionScope,
    SessionStatus,
)
from k8s_incident_agent.chat_sessions.repository import IncidentRepository, SessionRepository
from k8s_incident_agent.notifications.telegram import TelegramDeliveryReceipt
from k8s_incident_agent.telegram_chat.repository import TelegramChatRepository
from k8s_incident_agent.telegram_chat.schemas import TelegramInboundUpdate, TelegramUpdateState
from k8s_incident_agent.telegram_chat.worker import TelegramChatWorker


class FakeTelegramClient:
    def __init__(self, failure_status: str | None = None):
        self.failure_status = failure_status
        self.sent: list[dict[str, Any]] = []
        self.edited: list[dict[str, Any]] = []
        self.answered_callbacks: list[dict[str, Any]] = []
        self._counter = 100

    async def send_message(self, chat_id: str, text: str, *args, **kwargs) -> TelegramDeliveryReceipt:
        if self.failure_status:
            return TelegramDeliveryReceipt(
                message_id=None,
                status=self.failure_status,
                error="simulated delivery failure",
            )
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


class FakeSessionChatService:
    def __init__(self, session_factory: async_sessionmaker):
        self.session_factory = session_factory
        self.prepared_runs: list[Any] = []

    async def prepare(self, session_id: str, actor: ChatActor, message: str):
        async with self.session_factory() as db:
            repo = SessionRepository(db)
            session = await repo.require_writable(session_id, actor)
            claim = await repo.claim_run(session_id, actor.actor_id, datetime.now(timezone.utc), 300)
            user_msg = await repo.add_user_message(
                session, claim.run.id, actor, message, datetime.now(timezone.utc)
            )
            await flush(db)

        from k8s_incident_agent.chat_sessions.service import PreparedChatRun
        prepared = PreparedChatRun(
            session=session,
            run=claim.run,
            actor=actor,
            message=message,
            history=[],
            user_message=user_msg,
            context=None,  # type: ignore
        )
        self.prepared_runs.append(prepared)
        return prepared

    async def events(self, prepared):
        run_id = uuid4()
        events_list = [
            ("agent_message", {"content": f"Đang xử lý yêu cầu cho phiên {prepared.session.id[:8]}"}),
            ("answer_started", {}),
            ("answer_delta", {"content": f"Phản hồi từ AI cho: {prepared.message}"}),
            ("run_completed", {"status": "completed"}),
        ]
        for seq, (evt_type, payload) in enumerate(events_list, start=1):
            yield ChatEventEnvelope(
                run_id=run_id,
                sequence=seq,
                timestamp=datetime.now(timezone.utc),
                type=evt_type,
                payload=payload,
            )

        async with self.session_factory() as db:
            repo = SessionRepository(db)
            from k8s_incident_agent.chat_sessions.domain import ChatRunState
            await repo.finish_run(
                run_id=prepared.run.id,
                claim_token=prepared.run.claim_token,
                state=ChatRunState.COMPLETED,
                now=datetime.now(timezone.utc),
            )
            await flush(db)


@pytest.fixture
async def session_factory(mongo_session_factory):
    factory = mongo_session_factory
    yield factory


async def create_incident_with_session(factory, *, title: str, status: IncidentStatus = IncidentStatus.OPEN) -> tuple[IncidentCase, str]:
    now = datetime.now(timezone.utc)
    async with factory() as session:
        from k8s_incident_agent.chat_sessions.persistence import ChatSessionModel, IncidentCaseModel
        inc_id = str(uuid4())
        inc_model = IncidentCaseModel(
            id=inc_id,
            correlation_key=f"corr-{uuid4().hex[:8]}",
            status=status.value,
            title=title,
            primary_target_id="order-service",
            opened_at=now,
            created_at=now,
            updated_at=now,
        )
        if status == IncidentStatus.CLOSED:
            inc_model.closed_at = now
        await seed(session, inc_model)

        sess_status = SessionStatus.CLOSED if status == IncidentStatus.CLOSED else SessionStatus.ACTIVE
        sess_id = str(uuid4())
        sess_model = ChatSessionModel(
            id=sess_id,
            incident_id=inc_id,
            kind=SessionKind.INCIDENT.value,
            status=sess_status.value,
            scope_type=ScopeType.TARGET.value,
            target_id="order-service",
            title="Sự cố Đã Đóng" if status == IncidentStatus.CLOSED else title,
            title_state="NOT_REQUIRED",
            title_source="INCIDENT",
            created_by_source=ActorSource.SYSTEM.value,
            created_by_actor_id="system",
            created_at=now,
            updated_at=now,
        )
        if sess_status == SessionStatus.CLOSED:
            sess_model.closed_at = now
        await seed(session, sess_model)
        await flush(session)
        return inc_model.to_domain(), sess_id


@pytest.mark.asyncio
async def test_routing_two_parallel_incidents_in_same_chat(session_factory):
    # Setup 2 parallel incidents and sessions
    _, session_id_1 = await create_incident_with_session(session_factory, title="Sự cố CPU cao")
    _, session_id_2 = await create_incident_with_session(session_factory, title="Sự cố Memory Leak")

    now = datetime.now(timezone.utc)
    chat_id = 2001
    user_id = 3001

    # Add bindings for 2 alert messages in Telegram
    async with session_factory() as session:
        sess_repo = SessionRepository(session)
        await sess_repo.add_binding(
            session_id=session_id_1,
            chat_id=str(chat_id),
            message_id="1001",
            kind=BindingKind.ALERT_NOTIFICATION,
            notification_thread_id=None,
            now=now,
        )
        await sess_repo.add_binding(
            session_id=session_id_2,
            chat_id=str(chat_id),
            message_id="1002",
            kind=BindingKind.ALERT_NOTIFICATION,
            notification_thread_id=None,
            now=now,
        )
        await flush(session)

    telegram = FakeTelegramClient()
    chat_service = FakeSessionChatService(session_factory)
    worker = TelegramChatWorker(
        session_factory,
        session_chat_service=chat_service,
        telegram_client=telegram,
    )

    # 1. Reply to alert 1001 -> should route to session_id_1
    async with session_factory() as session:
        await TelegramChatRepository(session).enqueue(
            TelegramInboundUpdate(
                update_id=1,
                message_id=51,
                chat_id=chat_id,
                user_id=user_id,
                text="Xử lý sự cố CPU thế nào?",
                reply_to_message_id=1001,
            )
        )

    processed1 = await worker.process_next()
    assert processed1 is not None
    assert processed1.state == TelegramUpdateState.COMPLETED.value
    assert len(chat_service.prepared_runs) == 1
    assert chat_service.prepared_runs[0].session.id == session_id_1
    assert chat_service.prepared_runs[0].message == "Xử lý sự cố CPU thế nào?"

    # 2. Reply to alert 1002 -> should route to session_id_2
    async with session_factory() as session:
        await TelegramChatRepository(session).enqueue(
            TelegramInboundUpdate(
                update_id=2,
                message_id=52,
                chat_id=chat_id,
                user_id=user_id,
                text="Kiểm tra memory heap dump",
                reply_to_message_id=1002,
            )
        )

    processed2 = await worker.process_next()
    assert processed2 is not None
    assert processed2.state == TelegramUpdateState.COMPLETED.value
    assert len(chat_service.prepared_runs) == 2
    assert chat_service.prepared_runs[1].session.id == session_id_2
    assert chat_service.prepared_runs[1].message == "Kiểm tra memory heap dump"

    # Verify history in database for both sessions
    async with session_factory() as session:
        history1 = await SessionRepository(session).load_history(session_id_1)
        history2 = await SessionRepository(session).load_history(session_id_2)
    assert len(history1) >= 1
    assert history1[0].content == "Xử lý sự cố CPU thế nào?"
    assert len(history2) >= 1
    assert history2[0].content == "Kiểm tra memory heap dump"


@pytest.mark.asyncio
async def test_callback_query_flow_and_followup_reply(session_factory):
    _, session_id = await create_incident_with_session(session_factory, title="Sự cố Disk Full")
    chat_id = 2001
    user_id = 3001
    now = datetime.now(timezone.utc)

    # Initial alert notification message id 1005
    async with session_factory() as session:
        sess_repo = SessionRepository(session)
        await sess_repo.add_binding(
            session_id=session_id,
            chat_id=str(chat_id),
            message_id="1005",
            kind=BindingKind.ALERT_NOTIFICATION,
            notification_thread_id=None,
            now=now,
        )
        await flush(session)

    telegram = FakeTelegramClient()
    chat_service = FakeSessionChatService(session_factory)
    worker = TelegramChatWorker(
        session_factory,
        session_chat_service=chat_service,
        telegram_client=telegram,
    )

    # Operator clicks inline button -> callback query
    async with session_factory() as session:
        await TelegramChatRepository(session).enqueue(
            TelegramInboundUpdate(
                update_id=10,
                chat_id=chat_id,
                user_id=user_id,
                callback_query_id="cb-btn-1",
                callback_data=f"discuss:{session_id}",
            )
        )

    processed_cb = await worker.process_next()
    assert processed_cb is not None
    assert processed_cb.state == TelegramUpdateState.COMPLETED.value
    assert len(telegram.answered_callbacks) == 1
    assert telegram.answered_callbacks[0]["id"] == "cb-btn-1"

    # Discussion prompt was sent to chat with force_reply
    assert len(telegram.sent) == 1
    prompt_msg = telegram.sent[0]
    assert "Sự cố Disk Full" in prompt_msg["text"]
    assert prompt_msg["kwargs"].get("reply_markup", {}).get("force_reply") is True
    prompt_msg_id = prompt_msg["id"]

    # Verify DISCUSSION_PROMPT binding is stored
    async with session_factory() as session:
        sess_repo = SessionRepository(session)
        binding = await sess_repo.resolve_binding(chat_id=str(chat_id), message_id=str(prompt_msg_id))
    assert binding is not None
    assert binding.session_id == session_id
    assert binding.binding_kind == BindingKind.DISCUSSION_PROMPT.value

    # Operator replies to the discussion prompt
    async with session_factory() as session:
        await TelegramChatRepository(session).enqueue(
            TelegramInboundUpdate(
                update_id=11,
                message_id=77,
                chat_id=chat_id,
                user_id=user_id,
                text="Giải phóng log /var/log/app",
                reply_to_message_id=int(prompt_msg_id),
            )
        )

    processed_reply = await worker.process_next()
    assert processed_reply is not None
    assert processed_reply.state == TelegramUpdateState.COMPLETED.value
    assert len(chat_service.prepared_runs) == 1
    assert chat_service.prepared_runs[0].session.id == session_id
    assert chat_service.prepared_runs[0].message == "Giải phóng log /var/log/app"


@pytest.mark.asyncio
async def test_reply_to_closed_incident_rejects_with_audit_link(session_factory):
    _, session_id = await create_incident_with_session(
        session_factory, title="Sự cố Đã Đóng", status=IncidentStatus.CLOSED
    )
    chat_id = 2001
    user_id = 3001
    now = datetime.now(timezone.utc)

    async with session_factory() as session:
        sess_repo = SessionRepository(session)
        await sess_repo.add_binding(
            session_id=session_id,
            chat_id=str(chat_id),
            message_id="1010",
            kind=BindingKind.ALERT_NOTIFICATION,
            notification_thread_id=None,
            now=now,
        )
        await flush(session)

    telegram = FakeTelegramClient()
    chat_service = FakeSessionChatService(session_factory)
    worker = TelegramChatWorker(
        session_factory,
        session_chat_service=chat_service,
        telegram_client=telegram,
    )

    async with session_factory() as session:
        await TelegramChatRepository(session).enqueue(
            TelegramInboundUpdate(
                update_id=20,
                message_id=88,
                chat_id=chat_id,
                user_id=user_id,
                text="Thử gửi thêm câu hỏi",
                reply_to_message_id=1010,
            )
        )

    processed = await worker.process_next()
    assert processed is not None
    assert processed.state == TelegramUpdateState.COMPLETED.value
    # Did NOT invoke chat service
    assert len(chat_service.prepared_runs) == 0
    # Sent closed rejection notice with audit link
    assert len(telegram.sent) == 1
    assert "CLOSED" in telegram.sent[0]["text"]
    assert f"/assistant/{session_id}" in telegram.sent[0]["text"]


@pytest.mark.asyncio
async def test_unthreaded_message_uses_or_creates_adhoc_session(session_factory):
    chat_id = 2001
    user_id = 3001

    telegram = FakeTelegramClient()
    chat_service = FakeSessionChatService(session_factory)
    worker = TelegramChatWorker(
        session_factory,
        session_chat_service=chat_service,
        telegram_client=telegram,
    )

    # First, select target via /target command
    async with session_factory() as session:
        await TelegramChatRepository(session).enqueue(
            TelegramInboundUpdate(
                update_id=30,
                message_id=100,
                chat_id=chat_id,
                user_id=user_id,
                text="/target hotel-reservation",
            )
        )
    p_cmd = await worker.process_next()
    assert p_cmd is not None
    assert p_cmd.state == TelegramUpdateState.COMPLETED.value

    # Send unthreaded ordinary message
    async with session_factory() as session:
        await TelegramChatRepository(session).enqueue(
            TelegramInboundUpdate(
                update_id=31,
                message_id=101,
                chat_id=chat_id,
                user_id=user_id,
                text="Kiểm tra latency",
            )
        )

    p_msg1 = await worker.process_next()
    assert p_msg1 is not None
    assert p_msg1.state == TelegramUpdateState.COMPLETED.value
    assert len(chat_service.prepared_runs) == 1
    created_adhoc_session_id = chat_service.prepared_runs[0].session.id
    assert chat_service.prepared_runs[0].session.kind == SessionKind.ADHOC

    # Send a second unthreaded message -> should reuse the same adhoc session
    async with session_factory() as session:
        await TelegramChatRepository(session).enqueue(
            TelegramInboundUpdate(
                update_id=32,
                message_id=102,
                chat_id=chat_id,
                user_id=user_id,
                text="Còn lỗi 500 không?",
            )
        )

    p_msg2 = await worker.process_next()
    assert p_msg2 is not None
    assert p_msg2.state == TelegramUpdateState.COMPLETED.value
    assert len(chat_service.prepared_runs) == 2
    assert chat_service.prepared_runs[1].session.id == created_adhoc_session_id


@pytest.mark.asyncio
async def test_new_command_creates_new_adhoc_session(session_factory):
    chat_id = 2001
    user_id = 3001

    telegram = FakeTelegramClient()
    chat_service = FakeSessionChatService(session_factory)
    worker = TelegramChatWorker(
        session_factory,
        session_chat_service=chat_service,
        telegram_client=telegram,
    )

    # Run /new
    async with session_factory() as session:
        await TelegramChatRepository(session).enqueue(
            TelegramInboundUpdate(
                update_id=40,
                message_id=120,
                chat_id=chat_id,
                user_id=user_id,
                text="/new",
            )
        )

    processed = await worker.process_next()
    assert processed is not None
    assert processed.state == TelegramUpdateState.COMPLETED.value
    assert "Đã khởi tạo phiên hội thoại mới" in telegram.sent[0]["text"]

    async with session_factory() as session:
        adhoc_id = await TelegramChatRepository(session).get_adhoc_session(chat_id, user_id)
        assert adhoc_id is not None
        sess = await SessionRepository(session).get(adhoc_id)
        assert sess is not None
        assert sess.status == SessionStatus.ACTIVE


@pytest.mark.asyncio
async def test_nav_incident_callback_routes_to_discussion(session_factory):
    chat_id = 2001
    user_id = 3001
    _, session_id = await create_incident_with_session(session_factory, title="Sự cố Out Of Memory")

    telegram = FakeTelegramClient()
    chat_service = FakeSessionChatService(session_factory)
    worker = TelegramChatWorker(
        session_factory,
        session_chat_service=chat_service,
        telegram_client=telegram,
    )

    # 1. User clicks on incident navigation button
    async with session_factory() as session:
        await TelegramChatRepository(session).enqueue(
            TelegramInboundUpdate(
                update_id=50,
                chat_id=chat_id,
                user_id=user_id,
                callback_query_id="cq-inc-1",
                callback_data=f"nav:incident:{session_id}",
            )
        )

    p_nav = await worker.process_next()
    assert p_nav is not None
    assert p_nav.state == TelegramUpdateState.COMPLETED.value
    assert len(telegram.sent) == 1
    prompt_sent = telegram.sent[0]
    assert "Sự cố Out Of Memory" in prompt_sent["text"]
    assert f"inc:fix:{session_id}" in str(prompt_sent["kwargs"].get("reply_markup"))
    prompt_msg_id = int(prompt_sent["id"])

    # 2. Reply to that prompt -> should route to incident session
    async with session_factory() as session:
        await TelegramChatRepository(session).enqueue(
            TelegramInboundUpdate(
                update_id=51,
                message_id=151,
                chat_id=chat_id,
                user_id=user_id,
                text="Hãy kiểm tra heap memory của service",
                reply_to_message_id=prompt_msg_id,
            )
        )

    p_reply = await worker.process_next()
    assert p_reply is not None
    assert p_reply.state == TelegramUpdateState.COMPLETED.value
    assert len(chat_service.prepared_runs) == 1
    assert chat_service.prepared_runs[0].session.id == session_id
    assert chat_service.prepared_runs[0].message == "Hãy kiểm tra heap memory của service"


async def _bind_alert(factory, incident_id: str, session_id: str, chat_id: int, *, labels: dict[str, str]) -> None:
    from k8s_incident_agent.alerts.domain import AlertRecord
    from k8s_incident_agent.alerts.repository import AlertRepository
    from k8s_incident_agent.chat_sessions.persistence import IncidentAlertModel

    now = datetime.now(timezone.utc)
    alert = AlertRecord.raise_alert(
        fingerprint=f"fp-{uuid4().hex[:8]}",
        alert_name="QuickAlert",
        service="svc",
        environment="production",
        severity="critical",
        starts_at=now,
        labels=labels,
    )
    async with factory() as session:
        await AlertRepository(session).save(alert)
        await seed(session, 
            IncidentAlertModel(
                incident_id=incident_id,
                alert_id=alert.id,
                fingerprint=alert.fingerprint,
                attached_at=now,
                last_seen_at=now,
            )
        )
        await SessionRepository(session).add_binding(
            session_id=session_id,
            chat_id=str(chat_id),
            message_id="1200",
            kind=BindingKind.ALERT_NOTIFICATION,
            notification_thread_id=None,
            now=now,
        )
        await flush(session)


async def _click(factory, worker, chat_id: int, data: str, update_id: int):
    async with factory() as session:
        await TelegramChatRepository(session).enqueue(
            TelegramInboundUpdate(
                update_id=update_id,
                message_id=1200,
                chat_id=chat_id,
                user_id=3001,
                callback_query_id=f"cq-{update_id}",
                callback_data=data,
            )
        )
    return await worker.process_next()


@pytest.mark.asyncio
async def test_fix_button_runs_remediation_request_in_incident_session(session_factory):
    incident, session_id = await create_incident_with_session(session_factory, title="Sự cố Auth")
    await _bind_alert(session_factory, incident.id, session_id, 2001, labels={})
    telegram = FakeTelegramClient()
    chat_service = FakeSessionChatService(session_factory)
    worker = TelegramChatWorker(session_factory, session_chat_service=chat_service, telegram_client=telegram)

    processed = await _click(session_factory, worker, 2001, f"inc:fix:{session_id}", 60)

    assert processed.state == TelegramUpdateState.COMPLETED.value
    assert chat_service.prepared_runs[0].session.id == session_id
    assert "tạo yêu cầu hành động" in chat_service.prepared_runs[0].message
    assert "AI đề xuất xử lý" in telegram.sent[0]["text"]


@pytest.mark.asyncio
async def test_fix_button_on_its_incident_only_gives_advice(session_factory):
    incident, session_id = await create_incident_with_session(session_factory, title="Sự cố camera")
    await _bind_alert(session_factory, incident.id, session_id, 2001, labels={"domain": "its"})
    telegram = FakeTelegramClient()
    chat_service = FakeSessionChatService(session_factory)
    worker = TelegramChatWorker(session_factory, session_chat_service=chat_service, telegram_client=telegram)

    await _click(session_factory, worker, 2001, f"inc:fix:{session_id}", 61)

    message = chat_service.prepared_runs[0].message
    assert "KHÔNG tạo yêu cầu hành động" in message
    assert "Khuyến nghị xử lý" in telegram.sent[0]["text"]


@pytest.mark.asyncio
async def test_quick_button_from_unbound_chat_is_ignored(session_factory):
    _, session_id = await create_incident_with_session(session_factory, title="Sự cố khác")
    telegram = FakeTelegramClient()
    chat_service = FakeSessionChatService(session_factory)
    worker = TelegramChatWorker(session_factory, session_chat_service=chat_service, telegram_client=telegram)

    processed = await _click(session_factory, worker, 9999, f"inc:rca:{session_id}", 62)

    assert processed.state == TelegramUpdateState.COMPLETED.value
    assert chat_service.prepared_runs == []
    assert telegram.sent == []


@pytest.mark.asyncio
async def test_quick_button_retry_does_not_repeat_acknowledgement(session_factory):
    incident, session_id = await create_incident_with_session(session_factory, title="Sự cố retry")
    await _bind_alert(session_factory, incident.id, session_id, 2001, labels={})
    telegram = FakeTelegramClient()

    class FailingOnce(FakeSessionChatService):
        failed = False

        async def prepare(self, session_id, actor, message):
            if not FailingOnce.failed:
                FailingOnce.failed = True
                raise RuntimeError("LLM connection error")
            return await super().prepare(session_id, actor, message)

    chat_service = FailingOnce(session_factory)
    worker = TelegramChatWorker(session_factory, session_chat_service=chat_service, telegram_client=telegram)
    update = TelegramInboundUpdate(
        update_id=63, message_id=1200, chat_id=2001, user_id=3001,
        callback_query_id="cq-63", callback_data=f"inc:fix:{session_id}",
    )
    async with session_factory() as session:
        await TelegramChatRepository(session).enqueue(update)
    async with session_factory() as session:
        claimed = await TelegramChatRepository(session).claim_next()

    with pytest.raises(RuntimeError):
        await worker._handle_incident_quick(claimed, "fix", session_id)
    await worker._handle_incident_quick(claimed, "fix", session_id)

    acks = [m for m in telegram.sent if "AI đề xuất xử lý" in m["text"]]
    assert len(acks) == 1
    assert len(chat_service.prepared_runs) == 1
