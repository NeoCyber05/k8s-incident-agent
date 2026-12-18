"""End-to-End acceptance tests for Telegram action approval and lifecycle flow.

Covers:
1. Happy path: Telegram-bound session proposal -> initial card send ->
   Click 1 (Tiếp tục duyệt / APPROVE_BEGIN) leaves action AWAITING_APPROVAL and sends confirmation prompt ->
   Click 2 (Xác nhận phê duyệt / APPROVE_CONFIRM) by authorized approver transitions action to APPROVED ->
   ActionWorker executes and verifies -> action transitions to SUCCEEDED ->
   TelegramActionCardWorker edits initial proposal message to "Đã kiểm chứng" and revokes action controls.
2. Failure path: Executor failure transitions action to FAILED, card worker updates card to "Thất bại".
3. Failure path: Verification inconclusive transitions action to INCONCLUSIVE, card worker updates card.
4. Failure path: Telegram 429 rate limit retries card delivery while preserving ACP terminal state.
5. Failure path: Deleted Telegram message handling (reschedules non-terminal, suppresses terminal spam).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from unittest.mock import AsyncMock
import uuid
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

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
)
from k8s_incident_agent.actions.executors.base import ExecutorResult
from k8s_incident_agent.actions.repository import ActionRepository
from k8s_incident_agent.actions.service import PreconditionGateway
from k8s_incident_agent.actions.worker import ActionWorker, VerificationResult
from k8s_incident_agent.chat_sessions.domain import (
    BindingKind,
    ScopeType,
    SessionKind,
    SessionStatus,
)
from k8s_incident_agent.chat_sessions.persistence import (
    ChatChannelBindingModel,
    ChatSessionModel,
)
from k8s_incident_agent.notifications.telegram import TelegramDeliveryReceipt
from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.platform_kernel.database import Base
from k8s_incident_agent.telegram_chat.action_integration import (
    TelegramActionTransitionRecorder,
    build_runtime_action_service,
)
from k8s_incident_agent.telegram_chat.action_models import CallbackIntent
from k8s_incident_agent.telegram_chat.action_repository import TelegramActionCardRepository
from k8s_incident_agent.telegram_chat.action_worker import TelegramActionCardWorker
from k8s_incident_agent.telegram_chat.persistence import (
    TelegramChatTargetModel,
    TelegramChatUpdateModel,
)
from k8s_incident_agent.telegram_chat.repository import TelegramChatRepository
from k8s_incident_agent.telegram_chat.schemas import TelegramInboundMessage, TelegramUpdateState
from k8s_incident_agent.telegram_chat.worker import TelegramChatWorker

FIXED_NOW = datetime(2026, 9, 22, 10, 0, 0, tzinfo=timezone.utc)
CHAT_ID = 2001
APPROVER_USER_ID = 3002
NON_APPROVER_USER_ID = 3001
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
        self.edited_reply_markups: list[dict[str, Any]] = []
        self.callback_answers: list[str | None] = []
        self._counter = 1000

        # Hook for simulating network errors / rate limits / not found
        self.send_hook: Any = None
        self.edit_hook: Any = None

    async def send_message(
        self,
        chat_id: str,
        text: str,
        *,
        reply_markup: dict[str, Any] | None = None,
        reply_to_message_id: str | None = None,
        parse_mode: str | None = None,
    ) -> TelegramDeliveryReceipt:
        if self.send_hook:
            res = await self.send_hook("send_message", chat_id, text, reply_markup=reply_markup)
            if res is not None:
                return res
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
        if self.edit_hook:
            res = await self.edit_hook("edit_message", chat_id, message_id, text, reply_markup=reply_markup)
            if res is not None:
                return res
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
        self.edited_reply_markups.append({
            "chat_id": chat_id,
            "message_id": message_id,
            "reply_markup": reply_markup,
        })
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


def button_data(message: dict[str, Any], button_text: str) -> str:
    reply_markup = message.get("reply_markup") or {}
    for row in reply_markup.get("inline_keyboard", []):
        for btn in row:
            if btn.get("text") == button_text:
                return btn.get("callback_data", "")
    raise ValueError(f"Button with text '{button_text}' not found in message {message}")


@pytest.fixture
async def session_factory(monkeypatch):
    monkeypatch.setattr(settings, "TELEGRAM_ALLOWED_CHAT_IDS", str(CHAT_ID))
    monkeypatch.setattr(settings, "TELEGRAM_ALLOWED_USER_IDS", f"{APPROVER_USER_ID},{NON_APPROVER_USER_ID}")
    monkeypatch.setattr(settings, "TELEGRAM_ACTION_APPROVER_USER_IDS", str(APPROVER_USER_ID))

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    await engine.dispose()


@pytest.fixture
def telegram_client():
    return FakeTelegramTransport()


@pytest.fixture
def card_worker(session_factory, telegram_client):
    return TelegramActionCardWorker(
        session_factory=session_factory,
        telegram_client=telegram_client,
        now_fn=lambda: FIXED_NOW,
    )


@pytest.fixture
def chat_worker(session_factory, telegram_client):
    return TelegramChatWorker(
        session_factory=session_factory,
        telegram_client=telegram_client,
    )


@pytest.mark.e2e
@pytest.mark.asyncio
async def test_telegram_proposal_approval_execution_and_verified_card(
    session_factory,
    telegram_client,
    card_worker,
    chat_worker,
):
    """Full happy-path E2E flow:
    1. Create Telegram-bound session and propose scale_workload.
    2. card_worker.run_once() delivers initial proposal card.
    3. Click 1: 'Tiếp tục duyệt' -> confirmation prompt sent, action remains AWAITING_APPROVAL.
    4. Click 2: 'Xác nhận phê duyệt' -> action transitions to APPROVED.
    5. action_worker.run_once() -> executes and verifies -> action transitions to SUCCEEDED.
    6. card_worker.run_once() -> updates original proposal message to 'Đã kiểm chứng' and revokes action controls.
    """
    session_id = str(uuid.uuid4())

    # Step 1: Setup Telegram-bound session
    async with session_factory() as session:
        chat_session = ChatSessionModel(
            id=session_id,
            kind=SessionKind.ADHOC.value,
            status=SessionStatus.ACTIVE.value,
            title="Adhoc Ops Session",
            scope_type=ScopeType.TARGET.value,
            target_id="payments/api",
            created_by_source="TELEGRAM",
            created_by_actor_id=f"telegram:{APPROVER_USER_ID}",
        )
        target = TelegramChatTargetModel(
            chat_id=CHAT_ID,
            user_id=APPROVER_USER_ID,
            target_id="payments/api",
            adhoc_session_id=session_id,
        )
        session.add(chat_session)
        session.add(target)
        await session.commit()

        # Propose action via runtime service
        action_service = build_runtime_action_service(session)
        request = await action_service.propose(
            action_name="scale_workload",
            action_version="1",
            target=TARGET,
            arguments={"replicas": 3},
            source=ActionProposalSource.ASSISTANT_CONVERSATION,
            reason="restore checkout capacity",
            source_correlation_ids={"session_id": session_id},
        )
        await session.commit()
        request_id = request.id

    # Step 2: card_worker delivers initial proposal card
    assert await card_worker.run_once() is True
    assert len(telegram_client.sent) == 1
    proposal_msg = telegram_client.sent[-1]
    proposal_msg_id = int(proposal_msg["message_id"])

    # Verify buttons include 'Tiếp tục duyệt' and 'Từ chối'
    approve_begin_cb = button_data(proposal_msg, "Tiếp tục duyệt")
    assert approve_begin_cb.startswith("ac:")
    assert "Từ chối" in str(proposal_msg["reply_markup"])

    # Step 3: Click 1 - Click 'Tiếp tục duyệt' (APPROVE_BEGIN)
    async with session_factory() as session:
        await TelegramChatRepository(session).enqueue(
            TelegramInboundMessage(
                update_id=10001,
                chat_id=CHAT_ID,
                user_id=APPROVER_USER_ID,
                message_id=proposal_msg_id,
                callback_query_id="cbq_10001",
                callback_data=approve_begin_cb,
                username="sre_approver",
            )
        )

    res1 = await chat_worker.process_next()
    assert res1 is not None
    assert res1.state == TelegramUpdateState.COMPLETED.value

    # Action MUST still be AWAITING_APPROVAL
    async with session_factory() as session:
        req = await ActionRepository(session).get(request_id)
        assert req.state is ActionState.AWAITING_APPROVAL

    # A confirmation prompt must have been sent
    assert len(telegram_client.sent) >= 2
    prompt_msg = telegram_client.sent[-1]
    prompt_msg_id = int(prompt_msg["message_id"])
    assert "Xác nhận phê duyệt" in str(prompt_msg["reply_markup"])
    confirm_cb = button_data(prompt_msg, "Xác nhận phê duyệt")
    assert confirm_cb.startswith("ac:")

    # Step 4: Click 2 - Click 'Xác nhận phê duyệt' (APPROVE_CONFIRM)
    async with session_factory() as session:
        await TelegramChatRepository(session).enqueue(
            TelegramInboundMessage(
                update_id=10002,
                chat_id=CHAT_ID,
                user_id=APPROVER_USER_ID,
                message_id=prompt_msg_id,
                callback_query_id="cbq_10002",
                callback_data=confirm_cb,
                username="sre_approver",
            )
        )

    res2 = await chat_worker.process_next()
    assert res2 is not None
    assert res2.state == TelegramUpdateState.COMPLETED.value

    # Action MUST transition to APPROVED
    async with session_factory() as session:
        req = await ActionRepository(session).get(request_id)
        assert req.state is ActionState.APPROVED
        assert req.approval is not None
        assert req.approval.operator_id == f"telegram:{APPROVER_USER_ID}"

    # Step 5: ActionWorker executes and verifies
    runner = AsyncMock()
    runner.execute = AsyncMock(
        return_value=ExecutorResult(
            changed=True, identity={"name": "api", "kind": "Deployment"}
        )
    )
    recorder = TelegramActionTransitionRecorder(allowed_chat_ids=frozenset({CHAT_ID}))
    action_worker = ActionWorker(
        session_factory,
        runner=runner,
        transition_recorder=recorder,
    )
    assert await action_worker.run_once() is True

    # Action MUST transition to SUCCEEDED
    async with session_factory() as session:
        req = await ActionRepository(session).get(request_id)
        assert req.state is ActionState.SUCCEEDED

    # Step 6: card_worker updates original proposal card to terminal state
    assert await card_worker.run_once() is True
    assert len(telegram_client.edited) >= 1
    last_edit = telegram_client.edited[-1]
    assert last_edit["message_id"] == str(proposal_msg_id)
    assert "Đã kiểm chứng" in last_edit["text"]

    # Action controls must be revoked
    edit_markup = str(last_edit.get("reply_markup") or "")
    assert "Tiếp tục duyệt" not in edit_markup
    assert "Từ chối" not in edit_markup
    assert "Xác nhận phê duyệt" not in edit_markup


@pytest.mark.e2e
@pytest.mark.asyncio
async def test_e2e_executor_failure_marks_failed_and_updates_card(
    session_factory,
    telegram_client,
    card_worker,
    chat_worker,
):
    """Failure path: Executor failure transitions action to FAILED, card worker updates card to Thất bại."""
    session_id = str(uuid.uuid4())

    async with session_factory() as session:
        chat_session = ChatSessionModel(
            id=session_id,
            kind=SessionKind.ADHOC.value,
            status=SessionStatus.ACTIVE.value,
            title="Adhoc Ops Session",
            scope_type=ScopeType.TARGET.value,
            target_id="payments/api",
            created_by_source="TELEGRAM",
            created_by_actor_id=f"telegram:{APPROVER_USER_ID}",
        )
        target = TelegramChatTargetModel(
            chat_id=CHAT_ID,
            user_id=APPROVER_USER_ID,
            target_id="payments/api",
            adhoc_session_id=session_id,
        )
        session.add(chat_session)
        session.add(target)
        await session.commit()

        action_service = build_runtime_action_service(session)
        request = await action_service.propose(
            action_name="scale_workload",
            action_version="1",
            target=TARGET,
            arguments={"replicas": 3},
            source=ActionProposalSource.ASSISTANT_CONVERSATION,
            reason="restore checkout capacity",
            source_correlation_ids={"session_id": session_id},
        )
        await session.commit()
        request_id = request.id

    await card_worker.run_once()
    proposal_msg = telegram_client.sent[-1]
    proposal_msg_id = int(proposal_msg["message_id"])
    approve_begin_cb = button_data(proposal_msg, "Tiếp tục duyệt")

    # Click 1: APPROVE_BEGIN
    async with session_factory() as session:
        await TelegramChatRepository(session).enqueue(
            TelegramInboundMessage(
                update_id=10101,
                chat_id=CHAT_ID,
                user_id=APPROVER_USER_ID,
                message_id=proposal_msg_id,
                callback_query_id="cbq_10101",
                callback_data=approve_begin_cb,
                username="sre_approver",
            )
        )
    await chat_worker.process_next()
    prompt_msg = telegram_client.sent[-1]
    confirm_cb = button_data(prompt_msg, "Xác nhận phê duyệt")

    # Click 2: APPROVE_CONFIRM
    async with session_factory() as session:
        await TelegramChatRepository(session).enqueue(
            TelegramInboundMessage(
                update_id=10102,
                chat_id=CHAT_ID,
                user_id=APPROVER_USER_ID,
                message_id=int(prompt_msg["message_id"]),
                callback_query_id="cbq_10102",
                callback_data=confirm_cb,
                username="sre_approver",
            )
        )
    await chat_worker.process_next()

    # ActionWorker runs with failing runner
    runner = AsyncMock()
    runner.execute = AsyncMock(
        side_effect=RuntimeError("Kubernetes API deployment patch rejected: OOMKilled")
    )
    recorder = TelegramActionTransitionRecorder(allowed_chat_ids=frozenset({CHAT_ID}))
    action_worker = ActionWorker(
        session_factory,
        runner=runner,
        transition_recorder=recorder,
    )
    assert await action_worker.run_once() is True

    # ACP state must be FAILED
    async with session_factory() as session:
        req = await ActionRepository(session).get(request_id)
        assert req.state is ActionState.FAILED

    # Card worker converges card to FAILED
    assert await card_worker.run_once() is True
    last_edit = telegram_client.edited[-1]
    assert last_edit["message_id"] == str(proposal_msg_id)
    assert "Thực thi thất bại" in last_edit["text"]
    assert "Tiếp tục duyệt" not in str(last_edit.get("reply_markup") or "")


@pytest.mark.e2e
@pytest.mark.asyncio
async def test_e2e_verification_inconclusive_marks_inconclusive_and_updates_card(
    session_factory,
    telegram_client,
    card_worker,
    chat_worker,
):
    """Failure path: Verification inconclusive transitions action to INCONCLUSIVE, card worker updates card."""
    session_id = str(uuid.uuid4())

    async with session_factory() as session:
        chat_session = ChatSessionModel(
            id=session_id,
            kind=SessionKind.ADHOC.value,
            status=SessionStatus.ACTIVE.value,
            title="Adhoc Ops Session",
            scope_type=ScopeType.TARGET.value,
            target_id="payments/api",
            created_by_source="TELEGRAM",
            created_by_actor_id=f"telegram:{APPROVER_USER_ID}",
        )
        target = TelegramChatTargetModel(
            chat_id=CHAT_ID,
            user_id=APPROVER_USER_ID,
            target_id="payments/api",
            adhoc_session_id=session_id,
        )
        session.add(chat_session)
        session.add(target)
        await session.commit()

        action_service = build_runtime_action_service(session)
        request = await action_service.propose(
            action_name="scale_workload",
            action_version="1",
            target=TARGET,
            arguments={"replicas": 3},
            source=ActionProposalSource.ASSISTANT_CONVERSATION,
            reason="restore checkout capacity",
            source_correlation_ids={"session_id": session_id},
        )
        await session.commit()
        request_id = request.id

    await card_worker.run_once()
    proposal_msg = telegram_client.sent[-1]
    proposal_msg_id = int(proposal_msg["message_id"])
    approve_begin_cb = button_data(proposal_msg, "Tiếp tục duyệt")

    # Click 1: APPROVE_BEGIN
    async with session_factory() as session:
        await TelegramChatRepository(session).enqueue(
            TelegramInboundMessage(
                update_id=10201,
                chat_id=CHAT_ID,
                user_id=APPROVER_USER_ID,
                message_id=proposal_msg_id,
                callback_query_id="cbq_10201",
                callback_data=approve_begin_cb,
                username="sre_approver",
            )
        )
    await chat_worker.process_next()
    prompt_msg = telegram_client.sent[-1]
    confirm_cb = button_data(prompt_msg, "Xác nhận phê duyệt")

    # Click 2: APPROVE_CONFIRM
    async with session_factory() as session:
        await TelegramChatRepository(session).enqueue(
            TelegramInboundMessage(
                update_id=10202,
                chat_id=CHAT_ID,
                user_id=APPROVER_USER_ID,
                message_id=int(prompt_msg["message_id"]),
                callback_query_id="cbq_10202",
                callback_data=confirm_cb,
                username="sre_approver",
            )
        )
    await chat_worker.process_next()

    # ActionWorker runs with inconclusive verifier
    runner = AsyncMock()
    runner.execute = AsyncMock(
        return_value=ExecutorResult(
            changed=True, identity={"name": "api", "kind": "Deployment"}
        )
    )
    verifier = AsyncMock()
    verifier.verify = AsyncMock(
        return_value=VerificationResult(conclusive=False, succeeded=False, evidence=[])
    )
    recorder = TelegramActionTransitionRecorder(allowed_chat_ids=frozenset({CHAT_ID}))
    action_worker = ActionWorker(
        session_factory,
        runner=runner,
        verifier=verifier,
        transition_recorder=recorder,
    )
    assert await action_worker.run_once() is True

    # ACP state must be INCONCLUSIVE
    async with session_factory() as session:
        req = await ActionRepository(session).get(request_id)
        assert req.state is ActionState.INCONCLUSIVE

        # Card worker converges card to INCONCLUSIVE
        assert await card_worker.run_once() is True
        last_edit = telegram_client.edited[-1]
        assert last_edit["message_id"] == str(proposal_msg_id)
        assert "Chưa thể xác nhận kết quả" in last_edit["text"]
        assert "Tiếp tục duyệt" not in str(last_edit.get("reply_markup") or "")


@pytest.mark.e2e
@pytest.mark.asyncio
async def test_e2e_telegram_429_retry_preserves_acp_state(
    session_factory,
    telegram_client,
    card_worker,
):
    """Failure path: Telegram 429 rate limit retries card delivery while preserving ACP terminal state."""
    session_id = str(uuid.uuid4())

    async with session_factory() as session:
        chat_session = ChatSessionModel(
            id=session_id,
            kind=SessionKind.ADHOC.value,
            status=SessionStatus.ACTIVE.value,
            title="Adhoc Ops Session",
            scope_type=ScopeType.TARGET.value,
            target_id="payments/api",
            created_by_source="TELEGRAM",
            created_by_actor_id=f"telegram:{APPROVER_USER_ID}",
        )
        target = TelegramChatTargetModel(
            chat_id=CHAT_ID,
            user_id=APPROVER_USER_ID,
            target_id="payments/api",
            adhoc_session_id=session_id,
        )
        session.add(chat_session)
        session.add(target)
        await session.commit()

        action_service = build_runtime_action_service(session)
        request = await action_service.propose(
            action_name="scale_workload",
            action_version="1",
            target=TARGET,
            arguments={"replicas": 3},
            source=ActionProposalSource.ASSISTANT_CONVERSATION,
            reason="restore checkout capacity",
            source_correlation_ids={"session_id": session_id},
        )
        # Direct approve for delivery test
        request = await action_service.approve(
            request.id,
            fingerprint=request.fingerprint,
            actor_id="telegram:3002",
            reason="Approved via test",
        )
        await session.commit()
        request_id = request.id

    # Simulate 429 on first delivery attempt
    attempt_count = 0

    async def simulate_429(op, *args, **kwargs):
        nonlocal attempt_count
        attempt_count += 1
        if attempt_count == 1:
            return TelegramDeliveryReceipt(
                message_id=None,
                status="RETRYING",
                retry_after=5,
                error="Too Many Requests: retry after 5",
            )
        return None

    telegram_client.send_hook = simulate_429

    # First run fails with 429
    assert await card_worker.run_once() is True

    # ACP state MUST remain APPROVED regardless of Telegram HTTP 429
    async with session_factory() as session:
        req = await ActionRepository(session).get(request_id)
        assert req.state is ActionState.APPROVED
        card = await TelegramActionCardRepository(session).get_for_action_chat(request_id, CHAT_ID)
        assert card.delivery_state == "RETRYING"
        assert card.last_error_code == "RATE_LIMITED"

    # Advance clock past retry_after (5 seconds)
    advanced_now = FIXED_NOW + timedelta(seconds=10)
    card_worker.now = lambda: advanced_now
    telegram_client.send_hook = None

    # Second run succeeds
    assert await card_worker.run_once() is True
    async with session_factory() as session:
        card = await TelegramActionCardRepository(session).get_for_action_chat(request_id, CHAT_ID)
        assert card.delivery_state == "DELIVERED"
        assert card.message_id is not None


@pytest.mark.e2e
@pytest.mark.asyncio
async def test_e2e_deleted_telegram_message_handling(
    session_factory,
    telegram_client,
    card_worker,
):
    """Failure path: Deleted Telegram message handling (reschedules non-terminal, suppresses terminal spam)."""
    session_id = str(uuid.uuid4())

    # Part 1: Non-terminal card message deleted -> cleared and rescheduled
    async with session_factory() as session:
        chat_session = ChatSessionModel(
            id=session_id,
            kind=SessionKind.ADHOC.value,
            status=SessionStatus.ACTIVE.value,
            title="Adhoc Ops Session",
            scope_type=ScopeType.TARGET.value,
            target_id="payments/api",
            created_by_source="TELEGRAM",
            created_by_actor_id=f"telegram:{APPROVER_USER_ID}",
        )
        target = TelegramChatTargetModel(
            chat_id=CHAT_ID,
            user_id=APPROVER_USER_ID,
            target_id="payments/api",
            adhoc_session_id=session_id,
        )
        session.add(chat_session)
        session.add(target)
        await session.commit()

        action_service = build_runtime_action_service(session)
        request = await action_service.propose(
            action_name="scale_workload",
            action_version="1",
            target=TARGET,
            arguments={"replicas": 3},
            source=ActionProposalSource.ASSISTANT_CONVERSATION,
            reason="restore checkout capacity",
            source_correlation_ids={"session_id": session_id},
        )
        await session.commit()
        request_id = request.id

    # First send succeeds
    assert await card_worker.run_once() is True
    first_msg_id = telegram_client.sent[-1]["message_id"]

    # Action approved -> card worker will try to edit
    async with session_factory() as session:
        action_service = build_runtime_action_service(session)
        await action_service.approve(
            request_id,
            fingerprint=request.fingerprint,
            actor_id="telegram:3002",
            reason="Approved",
        )
        await session.commit()

    # Simulate Telegram message was deleted (edit returns 400 message not found)
    async def simulate_deleted(op, *args, **kwargs):
        return TelegramDeliveryReceipt(
            message_id=None,
            status="FAILED",
            error="Bad Request: message to edit not found",
        )

    telegram_client.edit_hook = simulate_deleted

    # Card worker runs edit, detects deleted message -> reschedules
    assert await card_worker.run_once() is True

    async with session_factory() as session:
        card = await TelegramActionCardRepository(session).get_for_action_chat(request_id, CHAT_ID)
        # Message ID was cleared and card rescheduled to PENDING
        assert card.message_id is None
        assert card.delivery_state == "PENDING"

    # Remove edit hook -> next run_once sends a new replacement message
    telegram_client.edit_hook = None
    assert await card_worker.run_once() is True
    assert len(telegram_client.sent) == 2
    new_msg_id = telegram_client.sent[-1]["message_id"]
    assert new_msg_id != first_msg_id

    # Part 2: Terminal card message deleted -> marked FAILED without spam
    # Advance action to SUCCEEDED
    async with session_factory() as session:
        recorder = TelegramActionTransitionRecorder(allowed_chat_ids=frozenset({CHAT_ID}))
        repo = ActionRepository(session, transition_recorder=recorder)
        req = await repo.get(request_id)
        req.transition_to(ActionState.EXECUTING, now=FIXED_NOW)
        req.transition_to(ActionState.VERIFYING, now=FIXED_NOW)
        req.transition_to(ActionState.SUCCEEDED, now=FIXED_NOW)
        await repo.save(req)
        await session.commit()

    # Simulate message deleted again on terminal edit
    telegram_client.edit_hook = simulate_deleted
    assert await card_worker.run_once() is True

    async with session_factory() as session:
        card = await TelegramActionCardRepository(session).get_for_action_chat(request_id, CHAT_ID)
        # Terminal card is marked FAILED to stop replacement spam
        assert card.delivery_state == "FAILED"
        assert card.last_error_code == "DELIVERY_FAILED"

        # ACP state is still SUCCEEDED
        req = await repo.get(request_id)
        assert req.state is ActionState.SUCCEEDED
