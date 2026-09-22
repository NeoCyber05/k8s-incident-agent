from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.agent.chat.schemas import ChatEventEnvelope
from aiops_its.notifications.telegram import TelegramDeliveryReceipt
from aiops_its.platform_kernel.database import Base
from aiops_its.telegram_chat.persistence import TelegramChatUpdateModel
from aiops_its.telegram_chat.repository import TelegramChatRepository
from aiops_its.telegram_chat.schemas import TelegramInboundMessage, TelegramUpdateState
from aiops_its.telegram_chat.worker import TelegramChatWorker


class FakeChatService:
    def __init__(self):
        self.requests = []

    async def events(self, request):
        self.requests.append(request)
        run_id = uuid4()
        payloads = [
            ("agent_message", {"content": "Tôi sẽ kiểm tra metrics."}),
            (
                "tool_started",
                {"tool_call_id": "call-1", "name": "query_prometheus_metric", "arguments": {}},
            ),
            (
                "tool_completed",
                {
                    "tool_call_id": "call-1",
                    "name": "query_prometheus_metric",
                    "status": "success",
                    "duration_ms": 12.5,
                },
            ),
            ("answer_started", {}),
            ("answer_delta", {"content": "Hệ thống đang ổn định."}),
            ("run_completed", {"status": "completed"}),
        ]
        for sequence, (event_type, payload) in enumerate(payloads, start=1):
            yield ChatEventEnvelope(
                run_id=run_id,
                sequence=sequence,
                timestamp=datetime.now(timezone.utc),
                type=event_type,
                payload=payload,
            )


class FakeTelegramClient:
    def __init__(self, failure_status: str | None = None):
        self.failure_status = failure_status
        self.sent = []
        self.edited = []

    async def send_message(self, chat_id: str, text: str, *args, **kwargs):
        if self.failure_status:
            return TelegramDeliveryReceipt(
                message_id=None,
                status=self.failure_status,
                error="simulated delivery failure",
                retry_after=2 if self.failure_status == "RETRYING" else None,
            )
        message_id = str(len(self.sent) + 1)
        self.sent.append({"id": message_id, "chat_id": chat_id, "text": text, "kwargs": kwargs})
        return TelegramDeliveryReceipt(message_id=message_id, status="SENT")

    async def edit_message(self, chat_id: str, message_id: str, text: str, *args, **kwargs):
        self.edited.append({"id": message_id, "chat_id": chat_id, "text": text, "kwargs": kwargs})
        return TelegramDeliveryReceipt(message_id=message_id, status="SENT")

    async def answer_callback_query(self, callback_query_id: str, text: str | None = None, *args, **kwargs):
        return {"ok": True}


@pytest.fixture
async def session_factory():
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    await engine.dispose()


async def enqueue(factory, update_id: int, text: str):
    async with factory() as session:
        await TelegramChatRepository(session).enqueue(
            TelegramInboundMessage(
                update_id=update_id,
                message_id=update_id + 100,
                chat_id=2001,
                user_id=3001,
                text=text,
            )
        )


@pytest.mark.asyncio
async def test_worker_runs_shared_graph_and_persists_conversation(session_factory):
    async with session_factory() as session:
        await TelegramChatRepository(session).set_target(2001, 3001, "hotel-reservation")

    await enqueue(session_factory, 601, "Kiểm tra hệ thống")
    chat_service = FakeChatService()
    telegram = FakeTelegramClient()
    worker = TelegramChatWorker(session_factory, chat_service=chat_service, telegram_client=telegram)

    processed = await worker.process_next()

    assert processed is not None
    assert processed.state == TelegramUpdateState.COMPLETED.value
    assert [item["text"].splitlines()[0] for item in telegram.sent] == [
        "Phân tích",
        "Công cụ sử dụng",
        "Đang tổng hợp kết quả…",
    ]
    assert telegram.edited[0]["id"] == telegram.sent[1]["id"]
    async with session_factory() as session:
        history = await TelegramChatRepository(session).get_history(2001, 3001)
    assert [(item.role, item.content) for item in history] == [
        ("user", "Kiểm tra hệ thống"),
        ("assistant", "Hệ thống đang ổn định."),
    ]

    await enqueue(session_factory, 602, "Còn cảnh báo nào không?")
    await worker.process_next()
    assert [(item.role, item.content) for item in chat_service.requests[1].history] == [
        ("user", "Kiểm tra hệ thống"),
        ("assistant", "Hệ thống đang ổn định."),
    ]
    assert chat_service.requests[0].target_id == "hotel-reservation"
    assert chat_service.requests[1].target_id == "hotel-reservation"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("/start", "Trợ lý vận hành"),
        ("/help", "Lệnh hỗ trợ"),
        ("/menu", "Trung tâm vận hành"),
        ("/targets", "Mục tiêu vận hành"),
        ("/incidents", "Sự cố đang mở"),
        ("/pending", "Hành động chờ duyệt"),
        ("/new", "khởi tạo phiên hội thoại mới"),
    ],
)
async def test_worker_handles_control_commands_without_running_graph(
    session_factory, command, expected
):
    await enqueue(session_factory, 610, command)
    chat_service = FakeChatService()
    telegram = FakeTelegramClient()
    worker = TelegramChatWorker(session_factory, chat_service=chat_service, telegram_client=telegram)

    processed = await worker.process_next()

    assert processed.state == TelegramUpdateState.COMPLETED.value
    assert expected.casefold() in telegram.sent[0]["text"].casefold()
    assert chat_service.requests == []


@pytest.mark.asyncio
async def test_start_command_does_not_say_read_only_and_mentions_approval(session_factory):
    await enqueue(session_factory, 611, "/start")
    telegram = FakeTelegramClient()
    worker = TelegramChatWorker(session_factory, chat_service=FakeChatService(), telegram_client=telegram)

    processed = await worker.process_next()
    assert processed.state == TelegramUpdateState.COMPLETED.value
    text = telegram.sent[0]["text"]
    assert "chỉ sử dụng công cụ đọc dữ liệu" not in text
    assert "đọc" in text.lower()
    assert "phê duyệt" in text.lower()


@pytest.mark.asyncio
async def test_worker_handles_navigation_callbacks(session_factory):
    from aiops_its.telegram_chat.commands import target_callback_token
    from aiops_its.telegram_chat.schemas import TelegramInboundUpdate

    async with session_factory() as session:
        await TelegramChatRepository(session).enqueue(
            TelegramInboundUpdate(
                update_id=612,
                chat_id=2001,
                user_id=3001,
                callback_query_id="cq-nav-1",
                callback_data="menu:targets",
            )
        )

    telegram = FakeTelegramClient()
    worker = TelegramChatWorker(session_factory, chat_service=FakeChatService(), telegram_client=telegram)

    processed = await worker.process_next()
    assert processed.state == TelegramUpdateState.COMPLETED.value
    assert any("Mục tiêu vận hành" in s["text"] for s in telegram.sent)


@pytest.mark.asyncio
async def test_target_command_persists_exact_target(session_factory):
    await enqueue(session_factory, 640, "/target hotel-reservation")
    chat_service = FakeChatService()
    telegram = FakeTelegramClient()
    worker = TelegramChatWorker(session_factory, chat_service=chat_service, telegram_client=telegram)

    processed = await worker.process_next()
    assert processed.state == TelegramUpdateState.COMPLETED.value
    assert "Đã chọn target vận hành: hotel-reservation" in telegram.sent[0]["text"]
    async with session_factory() as session:
        target = await TelegramChatRepository(session).get_target(2001, 3001)
    assert target == "hotel-reservation"


@pytest.mark.asyncio
async def test_message_without_selection_requests_target(session_factory):
    await enqueue(session_factory, 641, "Kiểm tra hệ thống")
    chat_service = FakeChatService()
    telegram = FakeTelegramClient()
    worker = TelegramChatWorker(session_factory, chat_service=chat_service, telegram_client=telegram)

    processed = await worker.process_next()
    assert processed.state == TelegramUpdateState.COMPLETED.value
    assert "chọn target" in telegram.sent[0]["text"].casefold()
    assert chat_service.requests == []


@pytest.mark.asyncio
async def test_reset_clears_only_callers_history_and_preserves_target(session_factory):
    async with session_factory() as session:
        repository = TelegramChatRepository(session)
        await repository.set_target(2001, 3001, "hotel-reservation")
        await repository.add_history_message(chat_id=2001, user_id=3001, role="user", content="old")
        await session.commit()
    await enqueue(session_factory, 620, "/reset")
    telegram = FakeTelegramClient()
    worker = TelegramChatWorker(session_factory, chat_service=FakeChatService(), telegram_client=telegram)

    await worker.process_next()

    async with session_factory() as session:
        assert await TelegramChatRepository(session).get_history(2001, 3001) == []
        assert await TelegramChatRepository(session).get_target(2001, 3001) == "hotel-reservation"
    assert "đã được làm mới" in telegram.sent[0]["text"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("delivery_state", "expected_state"),
    [("RETRYING", TelegramUpdateState.RETRYING.value), ("FAILED", TelegramUpdateState.FAILED.value)],
)
async def test_worker_classifies_delivery_failures(
    session_factory, delivery_state, expected_state
):
    async with session_factory() as session:
        await TelegramChatRepository(session).set_target(2001, 3001, "hotel-reservation")
    await enqueue(session_factory, 630, "Kiểm tra hệ thống")
    worker = TelegramChatWorker(
        session_factory,
        chat_service=FakeChatService(),
        telegram_client=FakeTelegramClient(failure_status=delivery_state),
    )

    processed = await worker.process_next()

    assert processed.state == expected_state
    async with session_factory() as session:
        stored = await session.get(TelegramChatUpdateModel, 630)
    assert stored.state == expected_state
    assert stored.last_error_code == "TELEGRAM_DELIVERY_FAILED"
