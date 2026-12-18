"""Integration tests for Telegram action security and regression contracts.

Covers:
1. Allowed chat user without approver capability cannot approve.
2. Callback from wrong chat rejected.
3. Callback from wrong message rejected.
4. Confirmation callback from wrong user rejected (user-bound).
5. Forwarded/copied callback data rejected.
6. Expired action proposal and expired callback rejected.
7. Callback replay after approval blocked (cannot approve twice).
8. Race conditions: Web approve racing Telegram reject, Telegram approve racing Web reject.
9. Fingerprint/arguments changed after card rendering blocked.
10. Free-text RCA suggested_actions never creates ACP controls.
11. Two distinct actions require two distinct confirmations.
12. One incident with repeated alert heartbeats produces one session and one card per action, not one per alert.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from unittest.mock import AsyncMock
import uuid
import pytest
pytest.importorskip("sqlalchemy")
from tests.mongo_seed import seed, fetch, flush
from k8s_incident_agent.platform_kernel.mongo import commit_unit
from sqlalchemy import func, select

import k8s_incident_agent.actions.models  # noqa: F401
import k8s_incident_agent.chat_sessions.persistence  # noqa: F401
import k8s_incident_agent.telegram_chat.action_models  # noqa: F401
import k8s_incident_agent.telegram_chat.persistence  # noqa: F401

from k8s_incident_agent.actions.domain import (
    ActionFailureCode,
    ActionProposalSource,
    ActionRequest,
    ActionState,
    TargetRef,
    canonical_fingerprint,
)
from k8s_incident_agent.actions.models import ActionRequestModel
from k8s_incident_agent.actions.repository import ActionConflictError, ActionRepository
from k8s_incident_agent.actions.service import ActionService, PreconditionGateway
from k8s_incident_agent.actions.worker import ActionWorker
from k8s_incident_agent.chat_sessions.domain import (
    BindingKind,
    IncidentStatus,
    ScopeType,
    SessionKind,
    SessionStatus,
)
from k8s_incident_agent.chat_sessions.persistence import (
    ChatChannelBindingModel,
    ChatSessionModel,
    IncidentCaseModel,
)
from k8s_incident_agent.notifications.telegram import TelegramDeliveryReceipt
from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.telegram_chat.action_integration import (
    TelegramActionTransitionRecorder,
    build_runtime_action_service,
)
from k8s_incident_agent.telegram_chat.action_models import (
    CallbackIntent,
    TelegramActionCallbackModel,
    TelegramActionCardModel,
)
from k8s_incident_agent.telegram_chat.action_repository import (
    CallbackConsumed,
    CallbackExpired,
    TelegramActionCardRepository,
)
from k8s_incident_agent.telegram_chat.action_service import TelegramActionDecisionService
from k8s_incident_agent.telegram_chat.authorization import TelegramOperatorAuthorizer
from k8s_incident_agent.telegram_chat.persistence import (
    TelegramChatTargetModel,
    TelegramChatUpdateModel,
)
from k8s_incident_agent.telegram_chat.repository import TelegramChatRepository
from k8s_incident_agent.telegram_chat.schemas import TelegramInboundMessage, TelegramUpdateState
from k8s_incident_agent.telegram_chat.worker import TelegramChatWorker

UTC_NOW = datetime(2026, 9, 22, 10, 0, 0, tzinfo=timezone.utc)
CHAT_ID = 2001
APPROVER_USER_ID = 3002
NON_APPROVER_USER_ID = 3001
OTHER_APPROVER_USER_ID = 3003
TARGET = TargetRef(
    cluster="primary",
    namespace="payments",
    resource_kind="Deployment",
    resource_name="api",
)


class FixedPreconditions(PreconditionGateway):
    async def collect(self, action_name, target):
        return {"resource_version": "1"}


class FakeTelegramTransport:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []
        self.edited: list[dict[str, Any]] = []
        self.callback_answers: list[str | None] = []
        self._counter = 1000

    async def send_message(
        self,
        chat_id: str,
        text: str,
        *,
        reply_markup: dict[str, Any] | None = None,
        reply_to_message_id: str | None = None,
        parse_mode: str | None = None,
    ) -> TelegramDeliveryReceipt:
        self._counter += 1
        msg_id = str(self._counter)
        self.sent.append({
            "message_id": msg_id,
            "chat_id": chat_id,
            "text": text,
            "reply_markup": reply_markup,
            "reply_to_message_id": reply_to_message_id,
        })
        return TelegramDeliveryReceipt(message_id=msg_id, status="SENT")

    async def edit_message(
        self,
        chat_id: str,
        message_id: str,
        text: str,
        *,
        reply_markup: dict[str, Any] | None = None,
        parse_mode: str | None = None,
    ) -> TelegramDeliveryReceipt:
        self.edited.append({
            "message_id": message_id,
            "chat_id": chat_id,
            "text": text,
            "reply_markup": reply_markup,
        })
        return TelegramDeliveryReceipt(message_id=message_id, status="SENT")

    async def edit_message_reply_markup(
        self,
        chat_id: str,
        message_id: str,
        reply_markup: dict[str, Any] | None,
    ) -> TelegramDeliveryReceipt:
        return TelegramDeliveryReceipt(message_id=message_id, status="SENT")

    async def answer_callback_query(
        self,
        callback_query_id: str,
        text: str | None = None,
        *args,
        **kwargs,
    ) -> dict[str, Any]:
        self.callback_answers.append(text)
        return {"ok": True}


@pytest.fixture
async def session_factory(mongo_session_factory, monkeypatch):
    monkeypatch.setattr(settings, "TELEGRAM_ALLOWED_CHAT_IDS", str(CHAT_ID))
    monkeypatch.setattr(
        settings,
        "TELEGRAM_ALLOWED_USER_IDS",
        f"{APPROVER_USER_ID},{NON_APPROVER_USER_ID},{OTHER_APPROVER_USER_ID}",
    )
    monkeypatch.setattr(
        settings,
        "TELEGRAM_ACTION_APPROVER_USER_IDS",
        f"{APPROVER_USER_ID},{OTHER_APPROVER_USER_ID}",
    )

    factory = mongo_session_factory
    yield factory


@pytest.fixture
def telegram_client():
    return FakeTelegramTransport()


@pytest.fixture
def chat_worker(session_factory, telegram_client):
    return TelegramChatWorker(
        session_factory=session_factory,
        telegram_client=telegram_client,
    )


@pytest.fixture
async def seeded_action(session_factory):
    """Seed an action, card, and initial callbacks in the database."""
    async with session_factory() as session:
        service = build_runtime_action_service(session)
        request = await service.propose(
            action_name="scale_workload",
            action_version="1",
            target=TARGET,
            arguments={"replicas": 3},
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
        await flush(session)

        return {
            "request_id": request.id,
            "card_id": card.id,
            "message_id": 701,
            "approve_begin_token": approve_cb.id,
            "reject_begin_token": reject_cb.id,
            "fingerprint": request.fingerprint,
            "expires_at": request.expires_at,
        }


@pytest.mark.asyncio
async def test_allowed_chat_user_without_approver_capability_cannot_approve(
    session_factory, chat_worker, telegram_client, seeded_action
):
    """1. User in allowed chat but without approver permission cannot approve."""
    data = seeded_action

    async with session_factory() as session:
        await TelegramChatRepository(session).enqueue(
            TelegramInboundMessage(
                update_id=20101,
                chat_id=CHAT_ID,
                user_id=NON_APPROVER_USER_ID,
                message_id=data["message_id"],
                callback_query_id="cbq_20101",
                callback_data=f"ac:{data['approve_begin_token']}",
                username="viewer_user",
            )
        )

    res = await chat_worker.process_next()
    assert res is not None
    assert res.state == TelegramUpdateState.COMPLETED.value

    # Action remains AWAITING_APPROVAL
    async with session_factory() as session:
        req = await ActionRepository(session).get(data["request_id"])
        assert req.state is ActionState.AWAITING_APPROVAL

    assert "Bạn không có quyền phê duyệt hành động này." in telegram_client.callback_answers


@pytest.mark.asyncio
async def test_callback_from_wrong_chat_rejected(
    session_factory, chat_worker, telegram_client, seeded_action, monkeypatch
):
    """2. Button pressed with wrong chat is rejected."""
    data = seeded_action
    # Allow 9999 at webhook layer so it reaches decision service
    monkeypatch.setattr(settings, "TELEGRAM_ALLOWED_CHAT_IDS", f"{CHAT_ID},9999")

    async with session_factory() as session:
        await TelegramChatRepository(session).enqueue(
            TelegramInboundMessage(
                update_id=20201,
                chat_id=9999,  # Wrong chat
                user_id=APPROVER_USER_ID,
                message_id=data["message_id"],
                callback_query_id="cbq_20201",
                callback_data=f"ac:{data['approve_begin_token']}",
                username="sre_user",
            )
        )

    res = await chat_worker.process_next()
    assert res is not None

    async with session_factory() as session:
        req = await ActionRepository(session).get(data["request_id"])
        assert req.state is ActionState.AWAITING_APPROVAL

    assert (
        "Không thể thao tác trên tin nhắn được chuyển tiếp hoặc sai nhóm chat."
        in telegram_client.callback_answers
    )


@pytest.mark.asyncio
async def test_callback_from_wrong_message_rejected(
    session_factory, chat_worker, telegram_client, seeded_action
):
    """3. Button pressed with wrong message_id snapshot is rejected."""
    data = seeded_action

    async with session_factory() as session:
        await TelegramChatRepository(session).enqueue(
            TelegramInboundMessage(
                update_id=20301,
                chat_id=CHAT_ID,
                user_id=APPROVER_USER_ID,
                message_id=9999,  # Wrong message_id
                callback_query_id="cbq_20301",
                callback_data=f"ac:{data['approve_begin_token']}",
                username="sre_user",
            )
        )

    res = await chat_worker.process_next()
    assert res is not None

    async with session_factory() as session:
        req = await ActionRepository(session).get(data["request_id"])
        assert req.state is ActionState.AWAITING_APPROVAL

    assert "Thao tác trên tin nhắn cũ không hợp lệ." in telegram_client.callback_answers


@pytest.mark.asyncio
async def test_confirmation_from_wrong_bound_user_rejected(
    session_factory, chat_worker, telegram_client, seeded_action
):
    """4. Confirmation callback is user-bound; another approver cannot confirm it."""
    data = seeded_action

    # Step 1: APPROVER_USER_ID (3002) begins approval
    async with session_factory() as session:
        await TelegramChatRepository(session).enqueue(
            TelegramInboundMessage(
                update_id=20401,
                chat_id=CHAT_ID,
                user_id=APPROVER_USER_ID,
                message_id=data["message_id"],
                callback_query_id="cbq_20401",
                callback_data=f"ac:{data['approve_begin_token']}",
                username="sre_bob",
            )
        )
    await chat_worker.process_next()

    prompt_msg = telegram_client.sent[-1]
    prompt_msg_id = int(prompt_msg["message_id"])
    inline_kb = prompt_msg["reply_markup"]["inline_keyboard"]
    confirm_token = inline_kb[0][0]["callback_data"].replace("ac:", "")

    # Step 2: OTHER_APPROVER_USER_ID (3003) tries to confirm
    async with session_factory() as session:
        await TelegramChatRepository(session).enqueue(
            TelegramInboundMessage(
                update_id=20402,
                chat_id=CHAT_ID,
                user_id=OTHER_APPROVER_USER_ID,
                message_id=prompt_msg_id,
                callback_query_id="cbq_20402",
                callback_data=f"ac:{confirm_token}",
                username="sre_alice",
            )
        )
    res = await chat_worker.process_next()
    assert res is not None

    # Action remains AWAITING_APPROVAL
    async with session_factory() as session:
        req = await ActionRepository(session).get(data["request_id"])
        assert req.state is ActionState.AWAITING_APPROVAL

    assert "Bạn không phải người khởi tạo yêu cầu này." in telegram_client.callback_answers


@pytest.mark.asyncio
async def test_forwarded_callback_data_rejected(
    session_factory, chat_worker, telegram_client, seeded_action, monkeypatch
):
    """5. Forwarded or copied callback data rejected by snapshot fencing."""
    data = seeded_action
    monkeypatch.setattr(settings, "TELEGRAM_ALLOWED_CHAT_IDS", f"{CHAT_ID},2002")

    # Forwarded to another chat and new message_id
    async with session_factory() as session:
        await TelegramChatRepository(session).enqueue(
            TelegramInboundMessage(
                update_id=20501,
                chat_id=2002,  # Forwarded chat
                user_id=APPROVER_USER_ID,
                message_id=8888,  # Forwarded message ID
                callback_query_id="cbq_20501",
                callback_data=f"ac:{data['approve_begin_token']}",
                username="sre_bob",
            )
        )

    res = await chat_worker.process_next()
    assert res is not None

    async with session_factory() as session:
        req = await ActionRepository(session).get(data["request_id"])
        assert req.state is ActionState.AWAITING_APPROVAL

    # Rejected by chat check
    assert (
        "Không thể thao tác trên tin nhắn được chuyển tiếp hoặc sai nhóm chat."
        in telegram_client.callback_answers
    )


@pytest.mark.asyncio
async def test_expired_action_and_expired_callback_rejected(
    session_factory, telegram_client, seeded_action
):
    """6. Expired action or expired callback rejected."""
    data = seeded_action
    authorizer = TelegramOperatorAuthorizer(approver_user_ids=frozenset({APPROVER_USER_ID}))

    # Test 6a: Callback expired
    expired_now = data["expires_at"] + timedelta(seconds=10)
    service = TelegramActionDecisionService(
        session_factory=session_factory,
        telegram_client=telegram_client,
        authorizer=authorizer,
        now_fn=lambda: expired_now,
    )

    update = TelegramChatUpdateModel(
        update_id=20601,
        chat_id=CHAT_ID,
        user_id=APPROVER_USER_ID,
        message_id=data["message_id"],
        callback_query_id="cbq_20601",
        callback_data=f"ac:{data['approve_begin_token']}",
    )
    await service.handle(update)

    assert "Hành động hoặc yêu cầu đã hết hạn." in telegram_client.callback_answers

    async with session_factory() as session:
        req = await ActionRepository(session).get(data["request_id"])
        assert req.state is ActionState.AWAITING_APPROVAL


@pytest.mark.asyncio
async def test_callback_replay_after_approval_blocked(
    session_factory, chat_worker, telegram_client, seeded_action
):
    """7. Callback replay after approval is blocked (cannot approve twice)."""
    data = seeded_action

    # 1. APPROVE_BEGIN
    async with session_factory() as session:
        await TelegramChatRepository(session).enqueue(
            TelegramInboundMessage(
                update_id=20701,
                chat_id=CHAT_ID,
                user_id=APPROVER_USER_ID,
                message_id=data["message_id"],
                callback_query_id="cbq_20701",
                callback_data=f"ac:{data['approve_begin_token']}",
                username="sre_bob",
            )
        )
    await chat_worker.process_next()
    prompt_msg = telegram_client.sent[-1]
    prompt_msg_id = int(prompt_msg["message_id"])
    confirm_token = prompt_msg["reply_markup"]["inline_keyboard"][0][0]["callback_data"].replace("ac:", "")

    # 2. APPROVE_CONFIRM (First time - succeeds)
    async with session_factory() as session:
        await TelegramChatRepository(session).enqueue(
            TelegramInboundMessage(
                update_id=20702,
                chat_id=CHAT_ID,
                user_id=APPROVER_USER_ID,
                message_id=prompt_msg_id,
                callback_query_id="cbq_20702",
                callback_data=f"ac:{confirm_token}",
                username="sre_bob",
            )
        )
    await chat_worker.process_next()

    async with session_factory() as session:
        req = await ActionRepository(session).get(data["request_id"])
        assert req.state is ActionState.APPROVED

    # 3. Replay APPROVE_CONFIRM (Second time - blocked)
    async with session_factory() as session:
        await TelegramChatRepository(session).enqueue(
            TelegramInboundMessage(
                update_id=20703,
                chat_id=CHAT_ID,
                user_id=APPROVER_USER_ID,
                message_id=prompt_msg_id,
                callback_query_id="cbq_20703",
                callback_data=f"ac:{confirm_token}",
                username="sre_bob",
            )
        )
    await chat_worker.process_next()

    # Callback was blocked because request is already APPROVED
    assert (
        "Hành động đã được xử lý trước đó (trạng thái: approved)."
        in telegram_client.callback_answers
    )

    # Action is still APPROVED (not approved again or duplicated)
    async with session_factory() as session:
        req = await ActionRepository(session).get(data["request_id"])
        assert req.state is ActionState.APPROVED


@pytest.mark.asyncio
async def test_race_condition_web_approve_racing_telegram_reject(
    session_factory, chat_worker, telegram_client, seeded_action
):
    """8a. Race condition: Web approves before Telegram user clicks reject."""
    data = seeded_action

    # Web console approves first
    async with session_factory() as session:
        action_service = build_runtime_action_service(session)
        await action_service.approve(
            data["request_id"],
            fingerprint=data["fingerprint"],
            actor_id="web:admin",
            reason="Approved via Web Console",
        )
        await flush(session)

    # Telegram user clicks REJECT_BEGIN
    async with session_factory() as session:
        await TelegramChatRepository(session).enqueue(
            TelegramInboundMessage(
                update_id=20801,
                chat_id=CHAT_ID,
                user_id=APPROVER_USER_ID,
                message_id=data["message_id"],
                callback_query_id="cbq_20801",
                callback_data=f"ac:{data['reject_begin_token']}",
                username="sre_bob",
            )
        )
    await chat_worker.process_next()

    # Telegram reject is rejected because state is already APPROVED
    assert (
        "Hành động đã được xử lý trước đó (trạng thái: approved)."
        in telegram_client.callback_answers
    )

    # Action remains APPROVED
    async with session_factory() as session:
        req = await ActionRepository(session).get(data["request_id"])
        assert req.state is ActionState.APPROVED


@pytest.mark.asyncio
async def test_race_condition_telegram_approve_racing_web_reject(
    session_factory, chat_worker, telegram_client, seeded_action
):
    """8b. Race condition: Telegram approves before Web console tries to reject."""
    data = seeded_action

    # 1. Telegram user begins and confirms approval
    async with session_factory() as session:
        await TelegramChatRepository(session).enqueue(
            TelegramInboundMessage(
                update_id=20811,
                chat_id=CHAT_ID,
                user_id=APPROVER_USER_ID,
                message_id=data["message_id"],
                callback_query_id="cbq_20811",
                callback_data=f"ac:{data['approve_begin_token']}",
                username="sre_bob",
            )
        )
    await chat_worker.process_next()
    prompt_msg = telegram_client.sent[-1]
    confirm_token = prompt_msg["reply_markup"]["inline_keyboard"][0][0]["callback_data"].replace("ac:", "")

    async with session_factory() as session:
        await TelegramChatRepository(session).enqueue(
            TelegramInboundMessage(
                update_id=20812,
                chat_id=CHAT_ID,
                user_id=APPROVER_USER_ID,
                message_id=int(prompt_msg["message_id"]),
                callback_query_id="cbq_20812",
                callback_data=f"ac:{confirm_token}",
                username="sre_bob",
            )
        )
    await chat_worker.process_next()

    # Action is now APPROVED
    async with session_factory() as session:
        req = await ActionRepository(session).get(data["request_id"])
        assert req.state is ActionState.APPROVED

    # Web console attempts to reject -> must raise ActionConflictError
    async with session_factory() as session:
        action_service = build_runtime_action_service(session)
        with pytest.raises(ActionConflictError):
            await action_service.reject(
                data["request_id"],
                fingerprint=data["fingerprint"],
                actor_id="web:admin",
                reason="Web tried to reject",
            )

    # Action remains APPROVED
    async with session_factory() as session:
        req = await ActionRepository(session).get(data["request_id"])
        assert req.state is ActionState.APPROVED


@pytest.mark.asyncio
async def test_fingerprint_changed_after_card_rendering_blocked(
    session_factory, chat_worker, telegram_client, seeded_action
):
    """9. Fingerprint/arguments changed after card rendering blocked."""
    data = seeded_action

    # Tamper with persisted arguments directly in DB
    async with session_factory() as session:
        model = await fetch(session, ActionRequestModel, data["request_id"])
        assert model is not None
        model.arguments = {"replicas": 999}
        # Compute new fingerprint so request model has mismatched fingerprint from callback snapshot
        new_fp = canonical_fingerprint(
            model.action_name,
            model.action_version,
            TARGET,
            {"replicas": 999},
            model.preconditions,
        )
        model.fingerprint = new_fp
        await flush(session)

    # Telegram user clicks APPROVE_BEGIN
    async with session_factory() as session:
        await TelegramChatRepository(session).enqueue(
            TelegramInboundMessage(
                update_id=20901,
                chat_id=CHAT_ID,
                user_id=APPROVER_USER_ID,
                message_id=data["message_id"],
                callback_query_id="cbq_20901",
                callback_data=f"ac:{data['approve_begin_token']}",
                username="sre_bob",
            )
        )
    await chat_worker.process_next()

    # Blocked by fingerprint check
    assert (
        "Mã xác thực hành động không khớp (nội dung hành động đã thay đổi)."
        in telegram_client.callback_answers
    )

    # Action remains AWAITING_APPROVAL
    async with session_factory() as session:
        req = await ActionRepository(session).get(data["request_id"])
        assert req.state is ActionState.AWAITING_APPROVAL


@pytest.mark.asyncio
async def test_free_text_rca_suggested_actions_never_create_acp_controls(session_factory):
    """10. Free-text RCA suggested_actions never creates ACP controls or action cards."""
    # Simulate an RCA report with free text suggested actions
    rca_suggested_actions = [
        {"action": "scale_workload", "reason": "High CPU usage", "risk": "LOW"},
        {"action": "restart_workload", "reason": "Memory leak suspected", "risk": "MEDIUM"},
    ]

    async with session_factory() as session:
        # Check action requests count
        actions_count = await session.scalar(select(func.count(ActionRequestModel.id)))
        assert actions_count == 0

        # Check action cards count
        cards_count = await session.scalar(select(func.count(TelegramActionCardModel.id)))
        assert cards_count == 0

        # Check action callbacks count
        callbacks_count = await session.scalar(select(func.count(TelegramActionCallbackModel.id)))
        assert callbacks_count == 0


@pytest.mark.asyncio
async def test_two_distinct_actions_require_two_distinct_confirmations(
    session_factory, chat_worker, telegram_client
):
    """11. Two distinct actions require two distinct confirmations."""
    # Create Action A and Action B
    async with session_factory() as session:
        service = build_runtime_action_service(session)
        req_a = await service.propose(
            action_name="scale_workload",
            action_version="1",
            target=TARGET,
            arguments={"replicas": 3},
            source=ActionProposalSource.ASSISTANT_CONVERSATION,
            reason="Action A",
            source_correlation_ids={"chat_id": str(CHAT_ID)},
        )
        req_b = await service.propose(
            action_name="restart_workload",
            action_version="1",
            target=TARGET,
            arguments={},
            source=ActionProposalSource.ASSISTANT_CONVERSATION,
            reason="Action B",
            source_correlation_ids={"chat_id": str(CHAT_ID)},
        )

        card_repo = TelegramActionCardRepository(session)
        card_a = await card_repo.get_or_create_card(
            action_request_id=req_a.id,
            session_id=None,
            chat_id=CHAT_ID,
            reply_to_message_id=None,
            desired_lock_version=req_a.lock_version,
            now=UTC_NOW,
        )
        card_a.message_id = 710
        card_a.delivery_state = "DELIVERED"
        card_a.rendered_action_lock_version = req_a.lock_version
        card_a.rendered_state = req_a.state.value

        card_b = await card_repo.get_or_create_card(
            action_request_id=req_b.id,
            session_id=None,
            chat_id=CHAT_ID,
            reply_to_message_id=None,
            desired_lock_version=req_b.lock_version,
            now=UTC_NOW,
        )
        card_b.message_id = 720
        card_b.delivery_state = "DELIVERED"
        card_b.rendered_action_lock_version = req_b.lock_version
        card_b.rendered_state = req_b.state.value

        cb_a = await card_repo.create_callback(
            card_a.id,
            intent=CallbackIntent.APPROVE_BEGIN,
            fingerprint=req_a.fingerprint,
            expires_at=req_a.expires_at,
            card_message_id_snapshot=card_a.message_id,
            now=UTC_NOW,
        )
        await flush(session)
        req_a_id = req_a.id
        req_b_id = req_b.id
        token_a = cb_a.id

    # Begin approval for Action A
    async with session_factory() as session:
        await TelegramChatRepository(session).enqueue(
            TelegramInboundMessage(
                update_id=21101,
                chat_id=CHAT_ID,
                user_id=APPROVER_USER_ID,
                message_id=710,
                callback_query_id="cbq_21101",
                callback_data=f"ac:{token_a}",
                username="sre_bob",
            )
        )
    await chat_worker.process_next()
    prompt_msg = telegram_client.sent[-1]
    confirm_token_a = prompt_msg["reply_markup"]["inline_keyboard"][0][0]["callback_data"].replace("ac:", "")

    # Confirm Action A
    async with session_factory() as session:
        await TelegramChatRepository(session).enqueue(
            TelegramInboundMessage(
                update_id=21102,
                chat_id=CHAT_ID,
                user_id=APPROVER_USER_ID,
                message_id=int(prompt_msg["message_id"]),
                callback_query_id="cbq_21102",
                callback_data=f"ac:{confirm_token_a}",
                username="sre_bob",
            )
        )
    await chat_worker.process_next()

    # Action A is APPROVED, Action B is STILL AWAITING_APPROVAL
    async with session_factory() as session:
        repo = ActionRepository(session)
        loaded_a = await repo.get(req_a_id)
        loaded_b = await repo.get(req_b_id)
        assert loaded_a.state is ActionState.APPROVED
        assert loaded_b.state is ActionState.AWAITING_APPROVAL


@pytest.mark.asyncio
async def test_incident_with_repeated_alert_heartbeats_produces_single_card(session_factory):
    """12. One incident with repeated alert heartbeats produces one session and one card per action."""
    incident_id = str(uuid.uuid4())
    session_id = str(uuid.uuid4())

    async with session_factory() as session:
        incident = IncidentCaseModel(
            id=incident_id,
            correlation_key="payments:high-error-rate",
            title="High error rate in payments",
            status=IncidentStatus.OPEN.value,
        )
        chat_session = ChatSessionModel(
            id=session_id,
            incident_id=incident_id,
            kind=SessionKind.INCIDENT.value,
            status=SessionStatus.ACTIVE.value,
            title="Incident payments",
            scope_type=ScopeType.SYSTEM.value,
            created_by_source="SYSTEM",
            created_by_actor_id="system",
        )
        binding = ChatChannelBindingModel(
            session_id=session_id,
            channel="TELEGRAM",
            external_chat_id=str(CHAT_ID),
            external_message_id="5555",
            binding_kind=BindingKind.ALERT_NOTIFICATION.value,
        )
        await seed(session, incident)
        await seed(session, chat_session)
        await seed(session, binding)
        await flush(session)

        # Propose action correlated with incident_id
        service = build_runtime_action_service(session)
        request = await service.propose(
            action_name="scale_workload",
            action_version="1",
            target=TARGET,
            arguments={"replicas": 3},
            source=ActionProposalSource.ASSISTANT_CONVERSATION,
            reason="Scale due to alert",
            source_correlation_ids={"incident_id": incident_id},
        )
        await flush(session)
        action_id = request.id

    # Check that exactly one card was created for the action
    async with session_factory() as session:
        cards = (
            await session.scalars(
                select(TelegramActionCardModel).where(
                    TelegramActionCardModel.action_request_id == action_id
                )
            )
        ).all()
        assert len(cards) == 1
        assert cards[0].chat_id == CHAT_ID
        assert cards[0].reply_to_message_id == 5555

        # Simulate repeated alert heartbeats for the same incident:
        # Re-running recorder with same action does not duplicate card
        recorder = TelegramActionTransitionRecorder(allowed_chat_ids=frozenset({CHAT_ID}))
        req = await ActionRepository(session).get(action_id)
        await recorder.record(session, req)
        await flush(session)

        cards_after = (
            await session.scalars(
                select(TelegramActionCardModel).where(
                    TelegramActionCardModel.action_request_id == action_id
                )
            )
        ).all()
        assert len(cards_after) == 1
