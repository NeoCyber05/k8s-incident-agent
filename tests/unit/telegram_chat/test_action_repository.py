from __future__ import annotations

from datetime import datetime, timedelta, timezone
import uuid
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.platform_kernel.database import Base
from aiops_its.actions.models import ActionRequestModel
from aiops_its.telegram_chat.action_models import (
    CallbackIntent,
    TelegramActionCardModel,
    TelegramActionCallbackModel,
)
from aiops_its.telegram_chat.action_repository import (
    CallbackConsumed,
    CallbackExpired,
    CallbackMessageMismatch,
    CallbackNotFound,
    CallbackUserMismatch,
    TelegramActionCardClaim,
    TelegramActionCardRepository,
)


@pytest.fixture
async def session_factory():
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    await engine.dispose()


@pytest.fixture
async def sample_action_request(session_factory):
    async with session_factory() as session:
        req = ActionRequestModel(
            id=f"req-{uuid.uuid4().hex[:8]}",
            idempotency_key=f"idem-{uuid.uuid4().hex[:8]}",
            action_name="scale_workload",
            action_version="1",
            fingerprint="fp-12345678",
            state="AWAITING_APPROVAL",
            lock_version=1,
            target_cluster="k8s-cluster",
            target_namespace="default",
            target_resource_kind="Deployment",
            target_resource_name="order-service",
            target_summary="Scale order-service to 3 replicas",
            source="ASSISTANT_CONVERSATION",
            source_correlation_ids={},
            arguments={"replicas": 3},
            preconditions={},
            transitions=[],
            reason="Scale up capacity",
            expected_impact="Increased throughput",
            blast_radius="Namespace default",
            planned_verification="Check ready pods",
            rollback_guidance="Scale down to 1",
            risk="MEDIUM",
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
        )
        session.add(req)
        await session.commit()
        return req


@pytest.mark.asyncio
async def test_get_or_create_card_creates_and_updates_desired_version(session_factory, sample_action_request):
    async with session_factory() as session:
        repo = TelegramActionCardRepository(session)
        card = await repo.get_or_create_card(
            action_request_id=sample_action_request.id,
            session_id=None,
            chat_id=2001,
            reply_to_message_id=None,
            desired_lock_version=1,
        )
        await session.commit()

        assert card.id is not None
        assert card.action_request_id == sample_action_request.id
        assert card.chat_id == 2001
        assert card.desired_action_lock_version == 1
        assert card.rendered_action_lock_version == -1
        assert card.delivery_state == "PENDING"

    # Call again with higher desired lock version
    async with session_factory() as session:
        repo = TelegramActionCardRepository(session)
        updated_card = await repo.get_or_create_card(
            action_request_id=sample_action_request.id,
            session_id=None,
            chat_id=2001,
            reply_to_message_id=None,
            desired_lock_version=2,
        )
        await session.commit()

        assert updated_card.id == card.id
        assert updated_card.desired_action_lock_version == 2


@pytest.mark.asyncio
async def test_callback_lifecycle_and_single_use_consumption(session_factory, sample_action_request):
    async with session_factory() as session:
        repo = TelegramActionCardRepository(session)
        card = await repo.get_or_create_card(
            action_request_id=sample_action_request.id,
            session_id=None,
            chat_id=2001,
            reply_to_message_id=None,
            desired_lock_version=1,
        )
        await session.commit()

        expires_at = datetime.now(timezone.utc) + timedelta(minutes=15)
        cb = await repo.create_callback(
            card_id=card.id,
            intent=CallbackIntent.APPROVE_CONFIRM,
            bound_user_id=3001,
            reason_code=None,
            fingerprint=sample_action_request.fingerprint,
            expires_at=expires_at,
            prompt_message_id=5001,
            card_message_id_snapshot=6001,
        )
        await session.commit()

        assert len(cb.id) == 22
        assert cb.card_id == card.id
        assert cb.intent == CallbackIntent.APPROVE_CONFIRM.value
        assert cb.bound_user_id == 3001
        assert cb.consumed_at is None

        # Resolve callback
        resolved = await repo.resolve_callback(cb.id)
        assert resolved.id == cb.id

        # Consume callback successfully
        now = datetime.now(timezone.utc)
        consumed = await repo.consume_callback(
            cb.id,
            user_id=3001,
            card_message_id=6001,
            now=now,
        )
        assert consumed.consumed_at == now
        await session.commit()

        # Second consume fails with CallbackConsumed
        with pytest.raises(CallbackConsumed):
            await repo.consume_callback(cb.id, user_id=3001, card_message_id=6001, now=now)


@pytest.mark.asyncio
async def test_consume_callback_validations(session_factory, sample_action_request):
    async with session_factory() as session:
        repo = TelegramActionCardRepository(session)
        card = await repo.get_or_create_card(
            action_request_id=sample_action_request.id,
            session_id=None,
            chat_id=2001,
            reply_to_message_id=None,
            desired_lock_version=1,
        )
        await session.commit()

        now = datetime.now(timezone.utc)

        # 1. Non-existent token raises CallbackNotFound
        with pytest.raises(CallbackNotFound):
            await repo.consume_callback("non_existent_token_12", user_id=3001, now=now)

        # 2. Expired token raises CallbackExpired
        expired_cb = await repo.create_callback(
            card_id=card.id,
            intent=CallbackIntent.APPROVE_CONFIRM,
            bound_user_id=3001,
            fingerprint=sample_action_request.fingerprint,
            expires_at=now - timedelta(seconds=10),
        )
        await session.commit()

        with pytest.raises(CallbackExpired):
            await repo.consume_callback(expired_cb.id, user_id=3001, now=now)

        # 3. User mismatch raises CallbackUserMismatch
        bound_cb = await repo.create_callback(
            card_id=card.id,
            intent=CallbackIntent.APPROVE_CONFIRM,
            bound_user_id=3001,
            fingerprint=sample_action_request.fingerprint,
            expires_at=now + timedelta(minutes=5),
        )
        await session.commit()

        with pytest.raises(CallbackUserMismatch):
            await repo.consume_callback(bound_cb.id, user_id=9999, now=now)

        # 4. Message snapshot mismatch raises CallbackMessageMismatch
        snap_cb = await repo.create_callback(
            card_id=card.id,
            intent=CallbackIntent.APPROVE_CONFIRM,
            bound_user_id=3001,
            fingerprint=sample_action_request.fingerprint,
            expires_at=now + timedelta(minutes=5),
            card_message_id_snapshot=7001,
        )
        await session.commit()

        with pytest.raises(CallbackMessageMismatch):
            await repo.consume_callback(
                snap_cb.id,
                user_id=3001,
                card_message_id=8888,
                now=now,
            )


@pytest.mark.asyncio
async def test_claim_due_card_and_delivery_lifecycle(session_factory, sample_action_request):
    async with session_factory() as session:
        repo = TelegramActionCardRepository(session)
        card = await repo.get_or_create_card(
            action_request_id=sample_action_request.id,
            session_id=None,
            chat_id=2001,
            reply_to_message_id=None,
            desired_lock_version=1,
        )
        await session.commit()

        now = datetime.now(timezone.utc)
        # Claim due card
        claim = await repo.claim_due_card(worker_id="worker-1", lease_seconds=60, now=now)
        assert claim is not None
        assert claim.card_id == card.id
        assert claim.action_request_id == sample_action_request.id
        assert claim.desired_action_lock_version == 1
        assert claim.attempt_count == 1
        await session.commit()

        # No more due cards
        second_claim = await repo.claim_due_card(worker_id="worker-2", lease_seconds=60, now=now)
        assert second_claim is None

        # mark_delivered with invalid claim token returns False
        ok_fake = await repo.mark_delivered(
            card.id,
            "invalid-token",
            message_id=9001,
            rendered_lock_version=1,
            rendered_state="AWAITING_APPROVAL",
            now=now,
        )
        assert ok_fake is False

        # mark_delivered with valid claim token
        ok = await repo.mark_delivered(
            card.id,
            claim.claim_token,
            message_id=9001,
            rendered_lock_version=1,
            rendered_state="AWAITING_APPROVAL",
            now=now,
        )
        assert ok is True
        await session.commit()

        # Verify delivered state
        fetched = await repo.get_by_id(card.id)
        assert fetched.delivery_state == "DELIVERED"
        assert fetched.message_id == 9001
        assert fetched.rendered_action_lock_version == 1
        assert fetched.rendered_state == "AWAITING_APPROVAL"
        assert fetched.claim_token is None


@pytest.mark.asyncio
async def test_mark_delivered_leaves_pending_if_desired_version_advanced(session_factory, sample_action_request):
    async with session_factory() as session:
        repo = TelegramActionCardRepository(session)
        card = await repo.get_or_create_card(
            action_request_id=sample_action_request.id,
            session_id=None,
            chat_id=2001,
            reply_to_message_id=None,
            desired_lock_version=2,
        )
        await session.commit()

        now = datetime.now(timezone.utc)
        claim = await repo.claim_due_card(worker_id="worker-1", lease_seconds=60, now=now)
        assert claim is not None

        # Delivered lock version is only 1, but desired is 2
        ok = await repo.mark_delivered(
            card.id,
            claim.claim_token,
            message_id=9002,
            rendered_lock_version=1,
            rendered_state="AWAITING_APPROVAL",
            now=now,
        )
        assert ok is True
        await session.commit()

        fetched = await repo.get_by_id(card.id)
        assert fetched.delivery_state == "PENDING"
        assert fetched.message_id == 9002
        assert fetched.rendered_action_lock_version == 1
        assert fetched.claim_token is None


@pytest.mark.asyncio
async def test_mark_retrying_and_stale_claim_recovery(session_factory, sample_action_request):
    async with session_factory() as session:
        repo = TelegramActionCardRepository(session)
        card = await repo.get_or_create_card(
            action_request_id=sample_action_request.id,
            session_id=None,
            chat_id=2001,
            reply_to_message_id=None,
            desired_lock_version=1,
        )
        await session.commit()

        now = datetime.now(timezone.utc)
        claim = await repo.claim_due_card(worker_id="worker-1", lease_seconds=30, now=now)
        assert claim is not None

        # mark_retrying
        retry_at = now + timedelta(seconds=10)
        retried = await repo.mark_retrying(
            card.id,
            claim.claim_token,
            available_at=retry_at,
            error_code="NETWORK_ERROR",
            error_message="Telegram timeout",
            now=now,
        )
        assert retried is True
        await session.commit()

        fetched = await repo.get_by_id(card.id)
        assert fetched.delivery_state == "RETRYING"
        assert fetched.available_at == retry_at
        assert fetched.last_error_code == "NETWORK_ERROR"
        assert fetched.last_error_message == "Telegram timeout"
        assert fetched.claim_token is None

        # Simulate a stale claimed card
        claim2 = await repo.claim_due_card(worker_id="worker-1", lease_seconds=10, now=retry_at + timedelta(seconds=1))
        assert claim2 is not None
        await session.commit()

        # Recover stale claims when lease expires
        future_time = retry_at + timedelta(seconds=60)
        recovered_count = await repo.recover_stale_claims(now=future_time)
        assert recovered_count == 1
        await session.commit()

        fetched2 = await repo.get_by_id(card.id)
        assert fetched2.delivery_state == "PENDING"
        assert fetched2.claim_token is None
        assert fetched2.last_error_code == "LEASE_EXPIRED"
