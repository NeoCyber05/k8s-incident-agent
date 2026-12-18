"""Integration tests for Telegram action card delivery and lifecycle convergence."""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import AsyncMock

import k8s_incident_agent.actions.models
import k8s_incident_agent.chat_sessions.persistence
import k8s_incident_agent.telegram_chat.action_models  # noqa: F401
import pytest
from tests.mongo_seed import flush
from k8s_incident_agent.platform_kernel.mongo import commit_unit
from k8s_incident_agent.actions.domain import (
    ActionProposalSource,
    ActionRequest,
    ActionRisk,
    ActionState,
    TargetRef,
)
from k8s_incident_agent.actions.executors.base import ExecutorResult
from k8s_incident_agent.actions.repository import ActionRepository
from k8s_incident_agent.actions.service import ActionService, PreconditionGateway
from k8s_incident_agent.actions.worker import ActionWorker
from k8s_incident_agent.notifications.telegram import TelegramClient, TelegramDeliveryReceipt
from k8s_incident_agent.telegram_chat.action_integration import TelegramActionTransitionRecorder
from k8s_incident_agent.telegram_chat.action_repository import TelegramActionCardRepository
from k8s_incident_agent.telegram_chat.action_worker import TelegramActionCardWorker

FIXED_NOW = datetime.now(timezone.utc)
CHAT_ID = 2001
TARGET = TargetRef(
    cluster="primary",
    namespace="payments",
    resource_kind="Deployment",
    resource_name="api",
)


class FixedPreconditions(PreconditionGateway):
    async def collect(self, action_name, target):
        return {"resource_version": "1"}


@pytest.fixture
async def session_factory(mongo_session_factory):
    factory = mongo_session_factory
    yield factory


class FakeTelegramTransport:
    def __init__(self):
        self.sent_messages: list[dict] = []
        self.edited_messages: list[dict] = []
        self._next_id = 1000

    async def send_message(
        self,
        chat_id: str,
        text: str,
        *,
        reply_markup: dict | None = None,
        reply_to_message_id: str | None = None,
        parse_mode: str | None = None,
    ) -> TelegramDeliveryReceipt:
        self._next_id += 1
        msg_id = str(self._next_id)
        self.sent_messages.append({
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
        reply_markup: dict | None = None,
        parse_mode: str | None = None,
    ) -> TelegramDeliveryReceipt:
        self.edited_messages.append({
            "message_id": message_id,
            "chat_id": chat_id,
            "text": text,
            "reply_markup": reply_markup,
        })
        return TelegramDeliveryReceipt(message_id=message_id, status="SENT")


@pytest.mark.asyncio
async def test_action_lifecycle_convergence_from_proposal_to_succeeded(session_factory):
    transport = FakeTelegramTransport()
    telegram_mock = AsyncMock(spec=TelegramClient)
    telegram_mock.send_message = AsyncMock(side_effect=transport.send_message)
    telegram_mock.edit_message = AsyncMock(side_effect=transport.edit_message)

    recorder = TelegramActionTransitionRecorder(
        allowed_chat_ids=frozenset({CHAT_ID}),
        now_fn=lambda: FIXED_NOW,
    )
    card_worker = TelegramActionCardWorker(
        session_factory=session_factory,
        telegram_client=telegram_mock,
        now_fn=lambda: FIXED_NOW,
    )

    # 1. Propose action and schedule card
    async with session_factory() as session:
        action_service = ActionService(
            session,
            precondition_gateway=FixedPreconditions(),
            transition_recorder=recorder,
        )
        request = await action_service.propose(
            action_name="scale_workload",
            action_version="1",
            target=TARGET,
            arguments={"replicas": 3},
            source=ActionProposalSource.ASSISTANT_CONVERSATION,
            source_correlation_ids={"chat_id": str(CHAT_ID)},
            reason="Scale up due to traffic",
        )
        card_repo = TelegramActionCardRepository(session)
        card = await card_repo.get_or_create_card(
            action_request_id=request.id,
            session_id=None,
            chat_id=CHAT_ID,
            reply_to_message_id=None,
            desired_lock_version=request.lock_version,
            now=FIXED_NOW,
        )
        card_id = card.id
        await flush(session)

    # 2. First delivery of proposal card
    assert await card_worker.run_once() is True
    assert len(transport.sent_messages) == 1
    sent_msg = transport.sent_messages[0]
    orig_msg_id = int(sent_msg["message_id"])

    # Verify buttons include "Tiếp tục duyệt" and "Từ chối"
    buttons = [
        btn["text"]
        for row in sent_msg["reply_markup"]["inline_keyboard"]
        for btn in row
    ]
    assert "Tiếp tục duyệt" in buttons
    assert "Từ chối" in buttons

    async with session_factory() as session:
        card = await TelegramActionCardRepository(session).get_by_id(card_id)
        assert card is not None
        assert card.message_id == orig_msg_id
        assert card.rendered_action_lock_version == 1
        assert card.rendered_state == ActionState.AWAITING_APPROVAL.value
        assert card.delivery_state == "DELIVERED"

    # 3. Action approved -> transitions to APPROVED
    async with session_factory() as session:
        action_service = ActionService(
            session,
            precondition_gateway=FixedPreconditions(),
            transition_recorder=recorder,
        )
        request = await action_service.approve(
            request.id,
            fingerprint=request.fingerprint,
            actor_id="telegram:3002",
            reason="Approved by SRE",
        )
        await flush(session)

    # Worker edits card to APPROVED
    assert await card_worker.run_once() is True
    assert len(transport.edited_messages) == 1
    edit1 = transport.edited_messages[-1]
    assert edit1["message_id"] == str(orig_msg_id)
    assert "Đã phê duyệt" in edit1["text"]

    # 4. Action execution and verification with ActionWorker
    runner = AsyncMock()

    async def execute_side_effect(*args, **kwargs):
        # Card worker runs while action is EXECUTING
        await card_worker.run_once()
        return ExecutorResult(
            changed=True, identity={"name": "api", "kind": "Deployment"}
        )

    runner.execute = AsyncMock(side_effect=execute_side_effect)
    action_worker = ActionWorker(
        session_factory,
        runner=runner,
        transition_recorder=recorder,
    )
    assert await action_worker.run_once() is True

    # Check that during execution, card was edited to EXECUTING
    assert len(transport.edited_messages) >= 2
    edit2 = transport.edited_messages[1]
    assert edit2["message_id"] == str(orig_msg_id)
    assert "Đang thực thi" in edit2["text"]

    # 5. Worker edits card to SUCCEEDED after action completes
    assert await card_worker.run_once() is True
    assert len(transport.edited_messages) == 3
    edit3 = transport.edited_messages[-1]
    assert edit3["message_id"] == str(orig_msg_id)
    assert "Đã kiểm chứng" in edit3["text"]

    # Check that approval buttons are revoked
    if edit3["reply_markup"] and "inline_keyboard" in edit3["reply_markup"]:
        terminal_buttons = [
            btn["text"]
            for row in edit3["reply_markup"]["inline_keyboard"]
            for btn in row
        ]
        assert "Tiếp tục duyệt" not in terminal_buttons
        assert "Từ chối" not in terminal_buttons


@pytest.mark.asyncio
async def test_concurrent_workers_fenced_by_claim_token(session_factory):
    telegram_mock = AsyncMock(spec=TelegramClient)
    telegram_mock.send_message = AsyncMock(
        return_value=TelegramDeliveryReceipt(message_id="7001", status="SENT")
    )

    worker_a = TelegramActionCardWorker(
        session_factory=session_factory,
        telegram_client=telegram_mock,
        worker_id="worker-a",
        lease_seconds=5,
        now_fn=lambda: FIXED_NOW,
    )
    worker_b = TelegramActionCardWorker(
        session_factory=session_factory,
        telegram_client=telegram_mock,
        worker_id="worker-b",
        lease_seconds=5,
        now_fn=lambda: FIXED_NOW,
    )

    # Create proposal and card
    async with session_factory() as session:
        req = ActionRequest.create(
            action_name="restart_workload",
            action_version="1",
            arguments={"workload_kind": "Deployment"},
            target=TARGET,
            target_summary="payments/api",
            source=ActionProposalSource.ASSISTANT_CONVERSATION,
            source_correlation_ids={"chat_id": str(CHAT_ID)},
            reason="Restart pod",
            expected_impact="Brief disruption under 5 seconds",
            risk=ActionRisk.MEDIUM,
            blast_radius="Payments API only",
            planned_verification="Check pod status",
            rollback_guidance="Restart again if needed",
            idempotency_key="idemp-restart-1",
            now=FIXED_NOW,
        )
        req.state = ActionState.AWAITING_APPROVAL
        await ActionRepository(session).create(req)
        card = await TelegramActionCardRepository(session).get_or_create_card(
            action_request_id=req.id,
            session_id=None,
            chat_id=CHAT_ID,
            reply_to_message_id=None,
            desired_lock_version=1,
            now=FIXED_NOW,
        )
        card_id = card.id
        await flush(session)

    # Worker A runs and delivers
    assert await worker_a.run_once() is True

    # Now simulate a second transition to EXECUTING
    async with session_factory() as session:
        card = await TelegramActionCardRepository(session).get_by_id(card_id)
        assert card is not None
        card.desired_action_lock_version = 2
        card.delivery_state = "PENDING"
        await flush(session)

    # Both workers see the card due, but only one can claim it
    # Worker A claims it first
    claim_a = None
    async with session_factory() as session:
        claim_a = await TelegramActionCardRepository(session).claim_due_card(
            worker_id="worker-a", lease_seconds=5, now=FIXED_NOW
        )
        assert claim_a is not None
        await flush(session)

    # Worker B tries to claim it immediately -> should be None
    async with session_factory() as session:
        claim_b = await TelegramActionCardRepository(session).claim_due_card(
            worker_id="worker-b", lease_seconds=5, now=FIXED_NOW
        )
        assert claim_b is None

    assert await worker_b.run_once() is False
