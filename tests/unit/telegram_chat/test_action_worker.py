"""Unit tests for TelegramActionCardWorker."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import aiops_its.actions.models
import aiops_its.chat_sessions.persistence
import aiops_its.telegram_chat.action_models  # noqa: F401
import pytest
from aiops_its.actions.domain import (
    ActionProposalSource,
    ActionRequest,
    ActionRisk,
    ActionState,
    TargetRef,
)
from aiops_its.actions.repository import ActionRepository
from aiops_its.notifications.telegram import TelegramClient, TelegramDeliveryReceipt
from aiops_its.platform_kernel.database import Base
from aiops_its.telegram_chat.action_models import TelegramActionCardModel
from aiops_its.telegram_chat.action_repository import TelegramActionCardRepository
from aiops_its.telegram_chat.action_worker import TelegramActionCardWorker
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

FIXED_NOW = datetime(2026, 9, 22, 10, 0, 0, tzinfo=timezone.utc)
CHAT_ID = 2001
TARGET = TargetRef(
    cluster="primary",
    namespace="payments",
    resource_kind="Deployment",
    resource_name="api",
)


@pytest.fixture
async def session_factory():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    await engine.dispose()


@pytest.fixture
def mock_telegram():
    client = AsyncMock(spec=TelegramClient)
    client.send_message = AsyncMock(
        return_value=TelegramDeliveryReceipt(message_id="5001", status="SENT")
    )
    client.edit_message = AsyncMock(
        return_value=TelegramDeliveryReceipt(message_id="5001", status="SENT")
    )
    return client


def _to_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


async def create_action_and_card(
    session_factory,
    *,
    state: ActionState = ActionState.AWAITING_APPROVAL,
    message_id: int | None = None,
    desired_lock_version: int = 1,
    rendered_lock_version: int = -1,
    delivery_state: str = "PENDING",
    attempt_count: int = 0,
    available_at: datetime | None = None,
) -> tuple[str, str]:
    now = FIXED_NOW
    req = ActionRequest.create(
        action_name="scale_workload",
        action_version="1",
        arguments={"replicas": 3},
        target=TARGET,
        target_summary="payments/api",
        source=ActionProposalSource.ASSISTANT_CONVERSATION,
        source_correlation_ids={"chat_id": str(CHAT_ID)},
        reason="Mitigate high latency",
        expected_impact="Brief disruption under 5 seconds",
        risk=ActionRisk.MEDIUM,
        blast_radius="Payments API only",
        planned_verification="Check replica count",
        rollback_guidance="Scale down if needed",
        idempotency_key=f"idemp-{uuid.uuid4().hex[:8]}",
        now=now,
    )
    if state != ActionState.PROPOSED:
        req.state = state
    req.lock_version = desired_lock_version

    async with session_factory() as session:
        action_repo = ActionRepository(session)
        await action_repo.create(req)

        card = TelegramActionCardModel(
            id=str(uuid.uuid4()),
            action_request_id=req.id,
            chat_id=CHAT_ID,
            message_id=message_id,
            desired_action_lock_version=desired_lock_version,
            rendered_action_lock_version=rendered_lock_version,
            delivery_state=delivery_state,
            available_at=available_at or now,
            attempt_count=attempt_count,
            created_at=now,
            updated_at=now,
        )
        session.add(card)
        await session.commit()
        return req.id, card.id


@pytest.mark.asyncio
async def test_first_delivery_sends_and_persists_message_id(session_factory, mock_telegram):
    _req_id, card_id = await create_action_and_card(session_factory)

    worker = TelegramActionCardWorker(
        session_factory=session_factory,
        telegram_client=mock_telegram,
        now_fn=lambda: FIXED_NOW,
    )

    assert await worker.run_once() is True

    # Assert send_message called
    mock_telegram.send_message.assert_awaited_once()
    mock_telegram.edit_message.assert_not_awaited()

    # Verify card state in database
    async with session_factory() as session:
        card = await TelegramActionCardRepository(session).get_by_id(card_id)
        assert card is not None
        assert card.message_id == 5001
        assert card.rendered_action_lock_version == 1
        assert card.rendered_state == ActionState.AWAITING_APPROVAL.value
        assert card.delivery_state == "DELIVERED"
        assert card.claim_token is None


@pytest.mark.asyncio
async def test_existing_card_is_edited_on_state_transition(session_factory, mock_telegram):
    _req_id, card_id = await create_action_and_card(
        session_factory,
        state=ActionState.EXECUTING,
        message_id=5001,
        desired_lock_version=2,
        rendered_lock_version=1,
    )

    worker = TelegramActionCardWorker(
        session_factory=session_factory,
        telegram_client=mock_telegram,
        now_fn=lambda: FIXED_NOW,
    )

    assert await worker.run_once() is True

    # Assert edit_message called with message_id="5001"
    mock_telegram.send_message.assert_not_awaited()
    mock_telegram.edit_message.assert_awaited_once()
    call_args = mock_telegram.edit_message.await_args
    assert call_args.kwargs["chat_id"] == str(CHAT_ID)
    assert call_args.kwargs["message_id"] == "5001"

    async with session_factory() as session:
        card = await TelegramActionCardRepository(session).get_by_id(card_id)
        assert card is not None
        assert card.message_id == 5001
        assert card.rendered_action_lock_version == 2
        assert card.rendered_state == ActionState.EXECUTING.value
        assert card.delivery_state == "DELIVERED"


@pytest.mark.asyncio
async def test_stale_claim_token_fencing_prevents_update(session_factory, mock_telegram):
    _req_id, card_id = await create_action_and_card(session_factory)

    # Worker A claims the card
    async with session_factory() as session:
        repo = TelegramActionCardRepository(session)
        claim_a = await repo.claim_due_card(
            worker_id="worker-a", lease_seconds=10, now=FIXED_NOW
        )
        assert claim_a is not None
        await session.commit()

    # Time passes, Worker B re-claims the expired card
    t2 = FIXED_NOW + timedelta(seconds=20)
    async with session_factory() as session:
        repo = TelegramActionCardRepository(session)
        claim_b = await repo.claim_due_card(
            worker_id="worker-b", lease_seconds=10, now=t2
        )
        assert claim_b is not None
        assert claim_b.claim_token != claim_a.claim_token
        await session.commit()

    # Worker A tries to mark delivered with stale claim_token
    async with session_factory() as session:
        repo = TelegramActionCardRepository(session)
        result = await repo.mark_delivered(
            card_id,
            claim_a.claim_token,
            message_id=9999,
            rendered_lock_version=1,
            rendered_state="AWAITING_APPROVAL",
            now=t2,
        )
        assert result is False

        # Card still belongs to Worker B
        card = await repo.get_by_id(card_id)
        assert card is not None
        assert card.claim_token == claim_b.claim_token
        assert card.message_id is None


@pytest.mark.asyncio
async def test_rate_limit_429_sets_retrying_with_retry_after(session_factory, mock_telegram):
    _req_id, card_id = await create_action_and_card(session_factory)

    mock_telegram.send_message.return_value = TelegramDeliveryReceipt(
        message_id=None,
        status="RETRYING",
        error="Rate limited by Telegram API (429)",
        retry_after=15.0,
    )

    worker = TelegramActionCardWorker(
        session_factory=session_factory,
        telegram_client=mock_telegram,
        now_fn=lambda: FIXED_NOW,
    )

    assert await worker.run_once() is True

    async with session_factory() as session:
        card = await TelegramActionCardRepository(session).get_by_id(card_id)
        assert card is not None
        assert card.delivery_state == "RETRYING"
        assert _to_utc(card.available_at) == FIXED_NOW + timedelta(seconds=15.0)
        assert card.last_error_code == "RATE_LIMITED"


@pytest.mark.asyncio
async def test_network_error_sets_retrying_with_exponential_backoff(
    session_factory, mock_telegram
):
    _req_id, card_id = await create_action_and_card(session_factory, attempt_count=0)

    mock_telegram.send_message.return_value = TelegramDeliveryReceipt(
        message_id=None,
        status="RETRYING",
        error="Network error: Connection refused",
    )

    worker = TelegramActionCardWorker(
        session_factory=session_factory,
        telegram_client=mock_telegram,
        now_fn=lambda: FIXED_NOW,
    )

    assert await worker.run_once() is True

    async with session_factory() as session:
        card = await TelegramActionCardRepository(session).get_by_id(card_id)
        assert card is not None
        assert card.delivery_state == "RETRYING"
        assert _to_utc(card.available_at) > FIXED_NOW
        assert card.last_error_code == "NETWORK_ERROR"


@pytest.mark.asyncio
async def test_message_not_modified_treated_as_sent(session_factory, mock_telegram):
    _req_id, card_id = await create_action_and_card(
        session_factory,
        state=ActionState.EXECUTING,
        message_id=5001,
        desired_lock_version=2,
        rendered_lock_version=1,
    )

    # Telegram client returns SENT when "message is not modified" occurs
    mock_telegram.edit_message.return_value = TelegramDeliveryReceipt(
        message_id="5001",
        status="SENT",
    )

    worker = TelegramActionCardWorker(
        session_factory=session_factory,
        telegram_client=mock_telegram,
        now_fn=lambda: FIXED_NOW,
    )

    assert await worker.run_once() is True

    async with session_factory() as session:
        card = await TelegramActionCardRepository(session).get_by_id(card_id)
        assert card is not None
        assert card.delivery_state == "DELIVERED"
        assert card.rendered_action_lock_version == 2


@pytest.mark.asyncio
async def test_deleted_non_terminal_message_clears_message_id_and_reschedules(
    session_factory, mock_telegram
):
    _req_id, card_id = await create_action_and_card(
        session_factory,
        state=ActionState.EXECUTING,
        message_id=5001,
        desired_lock_version=2,
        rendered_lock_version=1,
    )

    mock_telegram.edit_message.return_value = TelegramDeliveryReceipt(
        message_id=None,
        status="FAILED",
        error="Telegram API rejected request (400): Bad Request: message to edit not found",
    )

    worker = TelegramActionCardWorker(
        session_factory=session_factory,
        telegram_client=mock_telegram,
        now_fn=lambda: FIXED_NOW,
    )

    assert await worker.run_once() is True

    async with session_factory() as session:
        card = await TelegramActionCardRepository(session).get_by_id(card_id)
        assert card is not None
        # Non-terminal message cleared message_id to allow fresh send
        assert card.message_id is None
        assert card.delivery_state == "PENDING"
        assert _to_utc(card.available_at) == FIXED_NOW


@pytest.mark.asyncio
async def test_failed_terminal_card_records_error_and_does_not_spam_replacement(
    session_factory, mock_telegram
):
    _req_id, card_id = await create_action_and_card(
        session_factory,
        state=ActionState.SUCCEEDED,
        message_id=5001,
        desired_lock_version=3,
        rendered_lock_version=2,
    )

    mock_telegram.edit_message.return_value = TelegramDeliveryReceipt(
        message_id=None,
        status="FAILED",
        error="Telegram API rejected request (400): Bad Request: message to edit not found",
    )

    worker = TelegramActionCardWorker(
        session_factory=session_factory,
        telegram_client=mock_telegram,
        now_fn=lambda: FIXED_NOW,
    )

    assert await worker.run_once() is True

    async with session_factory() as session:
        card = await TelegramActionCardRepository(session).get_by_id(card_id)
        assert card is not None
        # Terminal card should NOT clear message_id or reschedule
        assert card.delivery_state == "FAILED"
        assert card.last_error_code == "DELIVERY_FAILED"


@pytest.mark.asyncio
async def test_coalescing_when_desired_lock_version_advances_during_io(
    session_factory, mock_telegram
):
    _req_id, card_id = await create_action_and_card(
        session_factory,
        desired_lock_version=1,
    )

    # Simulate: during Telegram send_message I/O, an action transition bumps desired_action_lock_version to 2
    async def simulate_io(*args, **kwargs):
        async with session_factory() as session:
            card = await TelegramActionCardRepository(session).get_by_id(card_id)
            assert card is not None
            card.desired_action_lock_version = 2
            await session.commit()
        return TelegramDeliveryReceipt(message_id="5001", status="SENT")

    mock_telegram.send_message.side_effect = simulate_io

    worker = TelegramActionCardWorker(
        session_factory=session_factory,
        telegram_client=mock_telegram,
        now_fn=lambda: FIXED_NOW,
    )

    assert await worker.run_once() is True

    async with session_factory() as session:
        card = await TelegramActionCardRepository(session).get_by_id(card_id)
        assert card is not None
        assert card.message_id == 5001
        assert card.rendered_action_lock_version == 1
        assert card.desired_action_lock_version == 2
        # Card should immediately be PENDING for the next round!
        assert card.delivery_state == "PENDING"
        assert _to_utc(card.available_at) == FIXED_NOW


@pytest.mark.asyncio
async def test_max_attempts_exceeded_marks_card_failed(session_factory, mock_telegram):
    _req_id, card_id = await create_action_and_card(
        session_factory,
        attempt_count=4,  # Next claim will be attempt 5
    )

    mock_telegram.send_message.return_value = TelegramDeliveryReceipt(
        message_id=None,
        status="RETRYING",
        error="Network error: Connection timed out",
    )

    worker = TelegramActionCardWorker(
        session_factory=session_factory,
        telegram_client=mock_telegram,
        max_attempts=5,
        now_fn=lambda: FIXED_NOW,
    )

    assert await worker.run_once() is True

    async with session_factory() as session:
        card = await TelegramActionCardRepository(session).get_by_id(card_id)
        assert card is not None
        assert card.delivery_state == "FAILED"
        assert card.last_error_code == "MAX_ATTEMPTS_EXCEEDED"


@pytest.mark.asyncio
async def test_recover_stale_claims(session_factory, mock_telegram):
    _req_id, card_id = await create_action_and_card(
        session_factory,
        delivery_state="CLAIMED",
        available_at=FIXED_NOW - timedelta(minutes=5),
    )
    async with session_factory() as session:
        card = await TelegramActionCardRepository(session).get_by_id(card_id)
        assert card is not None
        card.claim_token = "stale-token"
        card.lease_expires_at = FIXED_NOW - timedelta(seconds=10)
        card.claimed_by = "dead-worker"
        await session.commit()

    worker = TelegramActionCardWorker(
        session_factory=session_factory,
        telegram_client=mock_telegram,
        now_fn=lambda: FIXED_NOW,
    )

    recovered = await worker.recover_stale_claims()
    assert recovered == 1

    async with session_factory() as session:
        card = await TelegramActionCardRepository(session).get_by_id(card_id)
        assert card is not None
        assert card.delivery_state == "PENDING"
        assert card.claim_token is None
        assert card.lease_expires_at is None
        assert card.claimed_by is None
