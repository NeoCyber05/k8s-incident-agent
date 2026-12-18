from __future__ import annotations

from datetime import datetime, timedelta, timezone
import uuid
import pytest

from k8s_incident_agent.actions.domain import (
    ActionProposalSource,
    ActionRequest,
    ActionRisk,
    ActionState,
    TargetRef,
)
from k8s_incident_agent.actions.repository import ActionRepository
from k8s_incident_agent.telegram_chat.action_models import CallbackIntent
from k8s_incident_agent.telegram_chat.action_repository import (
    CallbackConsumed,
    CallbackExpired,
    CallbackMessageMismatch,
    CallbackNotFound,
    CallbackUserMismatch,
    TelegramActionCardRepository,
)


@pytest.fixture
async def session_factory(mongo_session_factory):
    factory = mongo_session_factory
    yield factory


@pytest.fixture
async def sample_action_request(session_factory):
    async with session_factory() as session:
        now = datetime.now(timezone.utc)
        req = ActionRequest(
            id=f"req-{uuid.uuid4().hex[:8]}",
            action_name="scale_workload",
            action_version="1",
            arguments={"replicas": 3},
            target=TargetRef(
                cluster="k8s-cluster",
                namespace="default",
                resource_kind="Deployment",
                resource_name="order-service",
            ),
            target_summary="Scale order-service to 3 replicas",
            source=ActionProposalSource.ASSISTANT_CONVERSATION,
            source_correlation_ids={},
            reason="Scale up capacity",
            expected_impact="Increased throughput",
            risk=ActionRisk.MEDIUM,
            blast_radius="Namespace default",
            planned_verification="Check ready pods",
            rollback_guidance="Scale down to 1",
            fingerprint="fp-12345678",
            idempotency_key=f"idem-{uuid.uuid4().hex[:8]}",
            created_at=now,
            updated_at=now,
            expires_at=now + timedelta(hours=1),
            state=ActionState.AWAITING_APPROVAL,
            transitions=[],
            lock_version=1,
            preconditions={},
        )
        await ActionRepository(session).create(req)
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

        now = datetime.now(timezone.utc)
        # Claim due card
        claim = await repo.claim_due_card(worker_id="worker-1", lease_seconds=60, now=now)
        assert claim is not None
        assert claim.card_id == card.id
        assert claim.action_request_id == sample_action_request.id
        assert claim.desired_action_lock_version == 1
        assert claim.attempt_count == 1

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

        fetched = await repo.get_by_id(card.id)
        assert fetched.delivery_state == "RETRYING"
        # BSON stores datetimes at millisecond precision; drop the sub-millisecond remainder.
        assert fetched.available_at == retry_at.replace(microsecond=(retry_at.microsecond // 1000) * 1000)
        assert fetched.last_error_code == "NETWORK_ERROR"
        assert fetched.last_error_message == "Telegram timeout"
        assert fetched.claim_token is None

        # Simulate a stale claimed card
        claim2 = await repo.claim_due_card(worker_id="worker-1", lease_seconds=10, now=retry_at + timedelta(seconds=1))
        assert claim2 is not None

        # Recover stale claims when lease expires
        future_time = retry_at + timedelta(seconds=60)
        recovered_count = await repo.recover_stale_claims(now=future_time)
        assert recovered_count == 1

        fetched2 = await repo.get_by_id(card.id)
        assert fetched2.delivery_state == "PENDING"
        assert fetched2.claim_token is None
        assert fetched2.last_error_code == "LEASE_EXPIRED"
