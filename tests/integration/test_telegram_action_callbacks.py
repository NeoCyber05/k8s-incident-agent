"""Integration tests for Telegram action callbacks with worker and database."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
import uuid
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.actions.domain import (
    ActionProposalSource,
    ActionRequest,
    ActionRisk,
    ActionState,
    TargetRef,
)
from aiops_its.actions.repository import ActionRepository
from aiops_its.actions.service import ActionService
from aiops_its.notifications.telegram import TelegramDeliveryReceipt
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.database import Base
from aiops_its.telegram_chat.action_integration import (
    TelegramActionTransitionRecorder,
    build_runtime_action_service,
)
from aiops_its.telegram_chat.action_models import (
    CallbackIntent,
    TelegramActionCardModel,
    TelegramActionCallbackModel,
)
from aiops_its.telegram_chat.action_repository import TelegramActionCardRepository
from aiops_its.telegram_chat.authorization import TelegramOperatorAuthorizer
from aiops_its.telegram_chat.persistence import (
    TelegramChatTargetModel,
    TelegramChatUpdateModel,
)
from aiops_its.telegram_chat.repository import TelegramChatRepository
from aiops_its.telegram_chat.schemas import TelegramInboundMessage, TelegramUpdateState
from aiops_its.telegram_chat.worker import TelegramChatWorker

import aiops_its.actions.models  # noqa: F401
import aiops_its.chat_sessions.persistence  # noqa: F401
import aiops_its.telegram_chat.action_models  # noqa: F401
import aiops_its.telegram_chat.persistence  # noqa: F401

UTC_NOW = datetime(2026, 9, 22, 8, 30, 0, tzinfo=timezone.utc)
TARGET = TargetRef(
    cluster="primary",
    namespace="payments",
    resource_kind="Deployment",
    resource_name="api",
)
APPROVER_USER_ID = 3002
NON_APPROVER_USER_ID = 3001
CHAT_ID = 2001


class FakeTelegramClient:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []
        self.edited: list[dict[str, Any]] = []
        self.callback_answers: list[str | None] = []
        self._counter = 100

    async def send_message(self, chat_id: str, text: str, *args, **kwargs) -> TelegramDeliveryReceipt:
        self._counter += 1
        msg_id = str(self._counter)
        self.sent.append({"id": msg_id, "chat_id": chat_id, "text": text, "kwargs": kwargs})
        return TelegramDeliveryReceipt(message_id=msg_id, status="SENT")

    async def edit_message(self, chat_id: str, message_id: str, text: str, *args, **kwargs) -> TelegramDeliveryReceipt:
        self.edited.append({"id": message_id, "chat_id": chat_id, "text": text, "kwargs": kwargs})
        return TelegramDeliveryReceipt(message_id=message_id, status="SENT")

    async def answer_callback_query(self, callback_query_id: str, text: str | None = None, *args, **kwargs) -> dict[str, Any]:
        self.callback_answers.append(text)
        return {"ok": True}


@pytest.fixture
async def session_factory(monkeypatch):
    monkeypatch.setattr(settings, "TELEGRAM_ALLOWED_CHAT_IDS", str(CHAT_ID))
    monkeypatch.setattr(settings, "TELEGRAM_ACTION_APPROVER_USER_IDS", str(APPROVER_USER_ID))
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    await engine.dispose()


@pytest.fixture
def telegram_client():
    return FakeTelegramClient()


@pytest.fixture
async def worker(session_factory, telegram_client):
    return TelegramChatWorker(
        session_factory=session_factory,
        telegram_client=telegram_client,
    )


@pytest.fixture
async def setup_action_flow(session_factory):
    async with session_factory() as session:
        # Propose action via runtime service
        service = build_runtime_action_service(session)
        request = await service.propose(
            action_name="scale_workload",
            action_version="1",
            arguments={"replicas": 3},
            target=TARGET,
            source=ActionProposalSource.ASSISTANT_CONVERSATION,
            reason="restore checkout capacity",
            source_correlation_ids={"chat_id": str(CHAT_ID)},
        )

        card_repo = TelegramActionCardRepository(session)
        card = await card_repo.get_or_create_card(
            action_request_id=request.id,
            session_id=None,
            chat_id=CHAT_ID,
            reply_to_message_id=None,
            desired_lock_version=request.lock_version,
            now=UTC_NOW,
        )
        card.message_id = 701
        card.delivery_state = "DELIVERED"
        card.rendered_action_lock_version = request.lock_version
        card.rendered_state = request.state.value

        approve_cb = await card_repo.create_callback(
            card.id,
            intent=CallbackIntent.APPROVE_BEGIN,
            fingerprint=request.fingerprint,
            expires_at=request.expires_at,
            card_message_id_snapshot=card.message_id,
            now=UTC_NOW,
        )
        reject_cb = await card_repo.create_callback(
            card.id,
            intent=CallbackIntent.REJECT_BEGIN,
            fingerprint=request.fingerprint,
            expires_at=request.expires_at,
            card_message_id_snapshot=card.message_id,
            now=UTC_NOW,
        )
        view_cb = await card_repo.create_callback(
            card.id,
            intent=CallbackIntent.VIEW_DETAIL,
            fingerprint=request.fingerprint,
            expires_at=request.expires_at,
            card_message_id_snapshot=card.message_id,
            now=UTC_NOW,
        )
        await session.commit()

        return {
            "request_id": request.id,
            "card_id": card.id,
            "approve_begin_token": approve_cb.id,
            "reject_begin_token": reject_cb.id,
            "view_detail_token": view_cb.id,
        }


@pytest.mark.asyncio
async def test_worker_processes_two_step_approval_callback(
    session_factory, worker, telegram_client, setup_action_flow
):
    data = setup_action_flow

    # 1. Enqueue APPROVE_BEGIN update
    async with session_factory() as session:
        chat_repo = TelegramChatRepository(session)
        await chat_repo.enqueue(
            TelegramInboundMessage(
                update_id=20001,
                chat_id=CHAT_ID,
                user_id=APPROVER_USER_ID,
                message_id=701,
                callback_query_id="cbq_20001",
                callback_data=f"ac:{data['approve_begin_token']}",
                username="operator_bob",
            )
        )

    # Process first update (APPROVE_BEGIN)
    res = await worker.process_next()
    assert res is not None
    assert res.state == TelegramUpdateState.COMPLETED.value

    # Check that confirmation prompt was sent
    assert len(telegram_client.sent) > 0
    prompt_msg = telegram_client.sent[-1]
    prompt_message_id = int(prompt_msg["id"])
    inline_keyboard = prompt_msg["kwargs"]["reply_markup"]["inline_keyboard"]
    confirm_token = inline_keyboard[0][0]["callback_data"].replace("ac:", "")

    # Action must still be AWAITING_APPROVAL
    async with session_factory() as session:
        req = await ActionRepository(session).get(data["request_id"])
        assert req.state is ActionState.AWAITING_APPROVAL

    # 2. Enqueue APPROVE_CONFIRM update
    async with session_factory() as session:
        chat_repo = TelegramChatRepository(session)
        await chat_repo.enqueue(
            TelegramInboundMessage(
                update_id=20002,
                chat_id=CHAT_ID,
                user_id=APPROVER_USER_ID,
                message_id=prompt_message_id,
                callback_query_id="cbq_20002",
                callback_data=f"ac:{confirm_token}",
                username="operator_bob",
            )
        )

    # Process second update (APPROVE_CONFIRM)
    res2 = await worker.process_next()
    assert res2 is not None
    assert res2.state == TelegramUpdateState.COMPLETED.value

    # Action must be APPROVED
    async with session_factory() as session:
        req = await ActionRepository(session).get(data["request_id"])
        assert req.state is ActionState.APPROVED
        assert req.approval is not None
        assert req.approval.operator_id == f"telegram:{APPROVER_USER_ID}"
        # Telegram card desired_action_lock_version should have been bumped
        card = await TelegramActionCardRepository(session).get_by_id(data["card_id"])
        assert card.desired_action_lock_version == req.lock_version


@pytest.mark.asyncio
async def test_worker_blocks_non_approver(
    session_factory, worker, telegram_client, setup_action_flow
):
    data = setup_action_flow

    # Enqueue APPROVE_BEGIN update from non-approver user
    async with session_factory() as session:
        chat_repo = TelegramChatRepository(session)
        await chat_repo.enqueue(
            TelegramInboundMessage(
                update_id=20003,
                chat_id=CHAT_ID,
                user_id=NON_APPROVER_USER_ID,
                message_id=701,
                callback_query_id="cbq_20003",
                callback_data=f"ac:{data['approve_begin_token']}",
                username="viewer_charlie",
            )
        )

    res = await worker.process_next()
    assert res is not None

    async with session_factory() as session:
        req = await ActionRepository(session).get(data["request_id"])
        assert req.state is ActionState.AWAITING_APPROVAL

    assert "Bạn không có quyền phê duyệt hành động này." in telegram_client.callback_answers
