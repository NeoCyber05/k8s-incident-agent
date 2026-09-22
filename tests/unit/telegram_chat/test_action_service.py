"""Unit tests for TelegramActionDecisionService: two-step approval and bounded rejection decisions."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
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
from aiops_its.notifications.telegram import TelegramDeliveryReceipt
from aiops_its.platform_kernel.database import Base
from aiops_its.telegram_chat.action_models import (
    CallbackIntent,
    TelegramActionCardModel,
    TelegramActionCallbackModel,
)
from aiops_its.telegram_chat.action_repository import (
    CallbackConsumed,
    TelegramActionCardRepository,
)
from aiops_its.telegram_chat.authorization import TelegramOperatorAuthorizer
from aiops_its.telegram_chat.persistence import TelegramChatUpdateModel
from aiops_its.telegram_chat.schemas import TelegramUpdateState

# Import TelegramActionDecisionService (will fail in Step 2 before implementation)
try:
    from aiops_its.telegram_chat.action_service import TelegramActionDecisionService
except ImportError:
    TelegramActionDecisionService = None  # type: ignore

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

    def last_message_has_button(self, text: str) -> bool:
        if not self.sent:
            return False
        last_msg = self.sent[-1]
        reply_markup = last_msg.get("kwargs", {}).get("reply_markup") or {}
        keyboard = reply_markup.get("inline_keyboard") or []
        for row in keyboard:
            for button in row:
                if text in button.get("text", ""):
                    return True
        return False


@pytest.fixture
async def session_factory():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    await engine.dispose()


@pytest.fixture
async def telegram_client():
    return FakeTelegramClient()


@pytest.fixture
def authorizer():
    return TelegramOperatorAuthorizer(approver_user_ids=frozenset({APPROVER_USER_ID}))


@pytest.fixture
async def setup_action_and_card(session_factory):
    async with session_factory() as session:
        # Create ActionRequest
        request = ActionRequest.create(
            action_name="scale_workload",
            action_version="1",
            arguments={"replicas": 3, "token": "secret_token_123"},
            target=TARGET,
            target_summary="payments/api",
            source=ActionProposalSource.ASSISTANT_CONVERSATION,
            source_correlation_ids={"chat_id": str(CHAT_ID)},
            reason="restore checkout capacity",
            expected_impact="Brief restart",
            risk=ActionRisk.MEDIUM,
            blast_radius="payments/api",
            planned_verification="rollout_status",
            rollback_guidance="revert replicas to 1",
            idempotency_key="idemp-action-777",
            now=UTC_NOW,
            request_id="act-req-777",
        )
        request.transition_to(ActionState.AWAITING_APPROVAL, now=UTC_NOW)
        action_repo = ActionRepository(session)
        await action_repo.create(request)

        # Create TelegramActionCard
        card_repo = TelegramActionCardRepository(session)
        card = await card_repo.get_or_create_card(
            action_request_id=request.id,
            session_id=None,
            chat_id=CHAT_ID,
            reply_to_message_id=None,
            desired_lock_version=request.lock_version,
            now=UTC_NOW,
        )
        card.message_id = 501
        card.delivery_state = "DELIVERED"
        card.rendered_action_lock_version = request.lock_version
        card.rendered_state = request.state.value

        # Create initial card callbacks
        approve_begin_cb = await card_repo.create_callback(
            card.id,
            intent=CallbackIntent.APPROVE_BEGIN,
            fingerprint=request.fingerprint,
            expires_at=request.expires_at,
            card_message_id_snapshot=card.message_id,
            now=UTC_NOW,
        )
        reject_begin_cb = await card_repo.create_callback(
            card.id,
            intent=CallbackIntent.REJECT_BEGIN,
            fingerprint=request.fingerprint,
            expires_at=request.expires_at,
            card_message_id_snapshot=card.message_id,
            now=UTC_NOW,
        )
        view_detail_cb = await card_repo.create_callback(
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
            "fingerprint": request.fingerprint,
            "card_id": card.id,
            "card_message_id": card.message_id,
            "approve_begin_token": approve_begin_cb.id,
            "reject_begin_token": reject_begin_cb.id,
            "view_detail_token": view_detail_cb.id,
        }


def make_callback_update(
    token_id: str,
    *,
    user_id: int = APPROVER_USER_ID,
    chat_id: int = CHAT_ID,
    message_id: int = 501,
    update_id: int = 10001,
    username: str = "operator_alice",
) -> TelegramChatUpdateModel:
    return TelegramChatUpdateModel(
        update_id=update_id,
        chat_id=chat_id,
        user_id=user_id,
        username=username,
        message_id=message_id,
        callback_query_id=f"cbq_{update_id}",
        callback_data=f"ac:{token_id}",
        state=TelegramUpdateState.QUEUED.value,
        created_at=UTC_NOW,
    )


@pytest.mark.asyncio
async def test_begin_approval_does_not_change_action_state(
    session_factory, telegram_client, authorizer, setup_action_and_card
):
    service = TelegramActionDecisionService(session_factory, telegram_client, authorizer)
    data = setup_action_and_card
    update = make_callback_update(data["approve_begin_token"], user_id=APPROVER_USER_ID)

    await service.handle(update)

    async with session_factory() as session:
        request = await ActionRepository(session).get(data["request_id"])
        assert request.state is ActionState.AWAITING_APPROVAL

    assert telegram_client.last_message_has_button("Xác nhận phê duyệt")


@pytest.mark.asyncio
async def test_confirmation_approves_once_for_bound_user(
    session_factory, telegram_client, authorizer, setup_action_and_card
):
    service = TelegramActionDecisionService(session_factory, telegram_client, authorizer)
    data = setup_action_and_card

    # 1. Begin approval
    update_begin = make_callback_update(data["approve_begin_token"], user_id=APPROVER_USER_ID)
    await service.handle(update_begin)

    # Find the newly created confirm callback token from sent prompt
    sent_msg = telegram_client.sent[-1]
    prompt_message_id = int(sent_msg["id"])
    inline_keyboard = sent_msg["kwargs"]["reply_markup"]["inline_keyboard"]
    confirm_cb_data = inline_keyboard[0][0]["callback_data"]
    confirm_token = confirm_cb_data.replace("ac:", "")

    # 2. Confirm approval
    update_confirm = make_callback_update(
        confirm_token,
        user_id=APPROVER_USER_ID,
        message_id=prompt_message_id,
        update_id=10002,
    )
    await service.handle(update_confirm)

    async with session_factory() as session:
        request = await ActionRepository(session).get(data["request_id"])
        assert request.state is ActionState.APPROVED
        assert request.approval is not None
        assert request.approval.operator_id == f"telegram:{APPROVER_USER_ID}"

    # 3. Replay confirm callback -> handled idempotently, callback already consumed
    update_replay = make_callback_update(
        confirm_token,
        user_id=APPROVER_USER_ID,
        message_id=prompt_message_id,
        update_id=10003,
    )
    await service.handle(update_replay)
    assert any("đã được" in (ans or "").lower() for ans in telegram_client.callback_answers)


@pytest.mark.asyncio
async def test_chat_member_without_approver_scope_cannot_approve(
    session_factory, telegram_client, authorizer, setup_action_and_card
):
    service = TelegramActionDecisionService(session_factory, telegram_client, authorizer)
    data = setup_action_and_card
    update = make_callback_update(data["approve_begin_token"], user_id=NON_APPROVER_USER_ID)

    await service.handle(update)

    async with session_factory() as session:
        request = await ActionRepository(session).get(data["request_id"])
        assert request.state is ActionState.AWAITING_APPROVAL

    assert "Bạn không có quyền phê duyệt hành động này." in telegram_client.callback_answers


@pytest.mark.asyncio
async def test_other_user_cannot_confirm_prompt_of_initiating_user(
    session_factory, telegram_client, authorizer, setup_action_and_card
):
    # Add another approver
    authorizer = TelegramOperatorAuthorizer(approver_user_ids=frozenset({APPROVER_USER_ID, 3003}))
    service = TelegramActionDecisionService(session_factory, telegram_client, authorizer)
    data = setup_action_and_card

    # User 3002 begins approval
    update_begin = make_callback_update(data["approve_begin_token"], user_id=APPROVER_USER_ID)
    await service.handle(update_begin)

    sent_msg = telegram_client.sent[-1]
    prompt_message_id = int(sent_msg["id"])
    confirm_cb_data = sent_msg["kwargs"]["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
    confirm_token = confirm_cb_data.replace("ac:", "")

    # User 3003 tries to confirm User 3002's prompt
    update_confirm_by_other = make_callback_update(
        confirm_token,
        user_id=3003,
        message_id=prompt_message_id,
        update_id=10004,
    )
    await service.handle(update_confirm_by_other)

    async with session_factory() as session:
        request = await ActionRepository(session).get(data["request_id"])
        # Must not be approved
        assert request.state is ActionState.AWAITING_APPROVAL

    assert any(
        "không phải người khởi tạo" in (ans or "").lower()
        or "mismatch" in (ans or "").lower()
        for ans in telegram_client.callback_answers
    )


@pytest.mark.asyncio
async def test_action_state_conflict_already_decided(
    session_factory, telegram_client, authorizer, setup_action_and_card
):
    service = TelegramActionDecisionService(session_factory, telegram_client, authorizer)
    data = setup_action_and_card

    # Transition action to APPROVED externally (e.g. via Web Console)
    async with session_factory() as session:
        repo = ActionRepository(session)
        req = await repo.get(data["request_id"])
        req.transition_to(ActionState.APPROVED, now=UTC_NOW)
        await repo.save(req)

    update = make_callback_update(data["approve_begin_token"], user_id=APPROVER_USER_ID)
    await service.handle(update)

    assert any(
        "đã được xử lý" in (ans or "").lower() or "không còn chờ duyệt" in (ans or "").lower()
        for ans in telegram_client.callback_answers
    )


@pytest.mark.asyncio
async def test_expired_action_or_callback_is_rejected(
    session_factory, telegram_client, authorizer, setup_action_and_card
):
    service = TelegramActionDecisionService(
        session_factory, telegram_client, authorizer, now_fn=lambda: UTC_NOW
    )
    data = setup_action_and_card

    # Expire callback
    async with session_factory() as session:
        cb = await TelegramActionCardRepository(session).resolve_callback(data["approve_begin_token"])
        cb.expires_at = UTC_NOW - timedelta(seconds=10)
        await session.commit()

    update = make_callback_update(data["approve_begin_token"], user_id=APPROVER_USER_ID)
    await service.handle(update)

    assert any("hết hạn" in (ans or "").lower() for ans in telegram_client.callback_answers)


@pytest.mark.asyncio
async def test_fingerprint_mismatch_is_rejected(
    session_factory, telegram_client, authorizer, setup_action_and_card
):
    service = TelegramActionDecisionService(session_factory, telegram_client, authorizer)
    data = setup_action_and_card

    # Alter callback snapshot fingerprint
    async with session_factory() as session:
        cb = await TelegramActionCardRepository(session).resolve_callback(data["approve_begin_token"])
        cb.action_fingerprint_snapshot = "tampered_fingerprint_hash"
        await session.commit()

    update = make_callback_update(data["approve_begin_token"], user_id=APPROVER_USER_ID)
    await service.handle(update)

    assert any(
        "không khớp" in (ans or "").lower() or "mismatch" in (ans or "").lower()
        for ans in telegram_client.callback_answers
    )


@pytest.mark.asyncio
async def test_forwarded_message_wrong_chat_is_rejected(
    session_factory, telegram_client, authorizer, setup_action_and_card
):
    service = TelegramActionDecisionService(session_factory, telegram_client, authorizer)
    data = setup_action_and_card

    # Wrong chat ID (forwarded to another group)
    update = make_callback_update(
        data["approve_begin_token"],
        user_id=APPROVER_USER_ID,
        chat_id=99999,
    )
    await service.handle(update)

    assert any(
        "không hợp lệ" in (ans or "").lower()
        or "chuyển tiếp" in (ans or "").lower()
        or "mismatch" in (ans or "").lower()
        for ans in telegram_client.callback_answers
    )


@pytest.mark.asyncio
async def test_approve_cancel_leaves_action_awaiting_approval(
    session_factory, telegram_client, authorizer, setup_action_and_card
):
    service = TelegramActionDecisionService(session_factory, telegram_client, authorizer)
    data = setup_action_and_card

    # 1. Begin approval
    update_begin = make_callback_update(data["approve_begin_token"], user_id=APPROVER_USER_ID)
    await service.handle(update_begin)

    sent_msg = telegram_client.sent[-1]
    prompt_message_id = int(sent_msg["id"])
    cancel_cb_data = sent_msg["kwargs"]["reply_markup"]["inline_keyboard"][1][0]["callback_data"]
    cancel_token = cancel_cb_data.replace("ac:", "")

    # 2. Cancel approval
    update_cancel = make_callback_update(
        cancel_token,
        user_id=APPROVER_USER_ID,
        message_id=prompt_message_id,
        update_id=10005,
    )
    await service.handle(update_cancel)

    async with session_factory() as session:
        request = await ActionRepository(session).get(data["request_id"])
        assert request.state is ActionState.AWAITING_APPROVAL

    assert any("hủy" in (ans or "").lower() for ans in telegram_client.callback_answers)
    # Check that prompt message keyboard was cleared or edited
    assert len(telegram_client.edited) > 0


@pytest.mark.asyncio
async def test_reject_begin_and_fixed_reason(
    session_factory, telegram_client, authorizer, setup_action_and_card
):
    service = TelegramActionDecisionService(session_factory, telegram_client, authorizer)
    data = setup_action_and_card

    # 1. Begin rejection
    update_begin = make_callback_update(data["reject_begin_token"], user_id=APPROVER_USER_ID)
    await service.handle(update_begin)

    sent_msg = telegram_client.sent[-1]
    prompt_message_id = int(sent_msg["id"])
    keyboard = sent_msg["kwargs"]["reply_markup"]["inline_keyboard"]

    # Locate "INSUFFICIENT_EVIDENCE" or "Chưa đủ bằng chứng" button
    evidence_cb_data = None
    for row in keyboard:
        for btn in row:
            if "bằng chứng" in btn["text"].lower() or "insufficient" in btn["text"].lower():
                evidence_cb_data = btn["callback_data"]
                break
    assert evidence_cb_data is not None
    evidence_token = evidence_cb_data.replace("ac:", "")

    # 2. Select fixed rejection reason
    update_reject = make_callback_update(
        evidence_token,
        user_id=APPROVER_USER_ID,
        message_id=prompt_message_id,
        update_id=10006,
    )
    await service.handle(update_reject)

    async with session_factory() as session:
        request = await ActionRepository(session).get(data["request_id"])
        assert request.state is ActionState.REJECTED
        assert request.approval is not None
        assert "chưa đủ bằng chứng" in request.approval.rejection_reason.lower()


@pytest.mark.asyncio
async def test_reject_custom_reason_reply(
    session_factory, telegram_client, authorizer, setup_action_and_card
):
    service = TelegramActionDecisionService(session_factory, telegram_client, authorizer)
    data = setup_action_and_card

    # 1. Begin rejection
    update_begin = make_callback_update(data["reject_begin_token"], user_id=APPROVER_USER_ID)
    await service.handle(update_begin)

    sent_msg = telegram_client.sent[-1]
    prompt_message_id = int(sent_msg["id"])
    keyboard = sent_msg["kwargs"]["reply_markup"]["inline_keyboard"]

    # Locate "Khác…" or "custom" button
    custom_cb_data = None
    for row in keyboard:
        for btn in row:
            if "khác" in btn["text"].lower() or "custom" in btn["text"].lower():
                custom_cb_data = btn["callback_data"]
                break
    assert custom_cb_data is not None
    custom_token = custom_cb_data.replace("ac:", "")

    # 2. Tap custom reason -> triggers ForceReply prompt
    update_custom = make_callback_update(
        custom_token,
        user_id=APPROVER_USER_ID,
        message_id=prompt_message_id,
        update_id=10007,
    )
    await service.handle(update_custom)

    force_reply_msg = telegram_client.sent[-1]
    force_reply_msg_id = int(force_reply_msg["id"])
    assert force_reply_msg.get("kwargs", {}).get("reply_markup", {}).get("force_reply") is True

    # 3. User replies with too short reason (< 3 chars)
    short_reply = TelegramChatUpdateModel(
        update_id=10008,
        chat_id=CHAT_ID,
        user_id=APPROVER_USER_ID,
        text="no",
        reply_to_message_id=force_reply_msg_id,
        state=TelegramUpdateState.QUEUED.value,
        created_at=UTC_NOW,
    )
    handled = await service.handle_reason_reply(short_reply)
    assert handled is True
    # Action must not be rejected yet
    async with session_factory() as session:
        request = await ActionRepository(session).get(data["request_id"])
        assert request.state is ActionState.AWAITING_APPROVAL

    # 4. User replies with valid custom reason
    valid_reply = TelegramChatUpdateModel(
        update_id=10009,
        chat_id=CHAT_ID,
        user_id=APPROVER_USER_ID,
        text="Không thực hiện scale lúc peak traffic",
        reply_to_message_id=force_reply_msg_id,
        state=TelegramUpdateState.QUEUED.value,
        created_at=UTC_NOW,
    )
    handled_valid = await service.handle_reason_reply(valid_reply)
    assert handled_valid is True

    async with session_factory() as session:
        request = await ActionRepository(session).get(data["request_id"])
        assert request.state is ActionState.REJECTED
        assert request.approval is not None
        assert "Không thực hiện scale lúc peak traffic" in request.approval.rejection_reason


@pytest.mark.asyncio
async def test_view_detail_redacts_secrets_and_has_no_decision_buttons(
    session_factory, telegram_client, authorizer, setup_action_and_card
):
    service = TelegramActionDecisionService(session_factory, telegram_client, authorizer)
    data = setup_action_and_card
    update = make_callback_update(data["view_detail_token"], user_id=APPROVER_USER_ID)

    await service.handle(update)

    detail_msg = telegram_client.sent[-1]
    text = detail_msg["text"]

    # Secrets must be redacted
    assert "secret_token_123" not in text
    # Full fingerprint present
    assert data["fingerprint"] in text
    # No decision buttons
    reply_markup = detail_msg.get("kwargs", {}).get("reply_markup") or {}
    keyboard = reply_markup.get("inline_keyboard") or []
    button_texts = [btn["text"] for row in keyboard for btn in row]
    assert not any("phê duyệt" in t.lower() for t in button_texts)
    assert not any("từ chối" in t.lower() for t in button_texts)
