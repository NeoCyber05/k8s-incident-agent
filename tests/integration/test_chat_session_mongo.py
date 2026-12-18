"""MongoDB persistence, concurrency, and isolation tests for chat sessions and action cards."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from k8s_incident_agent.actions.domain import ActionRequest, ActionRisk, ActionState, TargetRef
from k8s_incident_agent.chat_sessions.domain import (
    ActorSource,
    ChatActor,
    ChatMessage,
    MessageRole,
    ScopeType,
    SessionScope,
    SessionStatus,
    TitleSource,
)
from k8s_incident_agent.chat_sessions.repository import (
    SessionBusyError,
    SessionClosedError,
    SessionRepository,
)
from k8s_incident_agent.telegram_chat.action_models import CallbackIntent
from k8s_incident_agent.telegram_chat.action_repository import (
    CallbackConsumed,
    TelegramActionCardRepository,
)


@pytest.mark.mongo
@pytest.mark.asyncio
async def test_mongo_chat_session_crud_and_events(mongo_db):
    """Prove chat session creation, message append, and monotonic event sequencing on MongoDB."""
    repo = SessionRepository(mongo_db)
    now = datetime.now(timezone.utc)

    # 1. Create adhoc session
    session = await repo.create_adhoc(
        actor_id="operator-1",
        scope=SessionScope(type=ScopeType.SYSTEM),
        now=now,
        source=ActorSource.WEB,
        display_name="Operator 1",
    )
    assert session.id is not None
    assert session.status == SessionStatus.ACTIVE

    # 2. Add user message and verify event sequence increment
    actor = ChatActor(source=ActorSource.WEB, actor_id="operator-1", display_name="Operator 1")
    msg1 = await repo.add_user_message(
        session=session,
        run_id="run-1",
        actor=actor,
        content="Hello AIOps assistant",
        now=now,
    )
    assert msg1.id is not None

    # Verify event stored with sequence = 1
    events = await repo.list_events(session.id, after=0)
    assert len(events) >= 1
    assert events[0].sequence == 1
    assert events[0].event_type == "user_message"

    # Append assistant message
    asst_msg = ChatMessage(
        id=str(uuid4()),
        session_id=session.id,
        run_id="run-1",
        role=MessageRole.ASSISTANT,
        actor_source=ActorSource.SYSTEM,
        actor_id="system",
        actor_display_name="AIOps",
        content="I am ready to help.",
        created_at=now + timedelta(seconds=1),
    )
    await repo.append_message(asst_msg)

    # Load history
    history = await repo.load_history(session.id, limit=10)
    assert len(history) == 2
    assert history[0].role == MessageRole.USER
    assert history[1].role == MessageRole.ASSISTANT

    # First turn
    first_u, first_a = await repo.get_first_turn(session.id)
    assert first_u == "Hello AIOps assistant"
    assert first_a == "I am ready to help."


@pytest.mark.mongo
@pytest.mark.asyncio
async def test_mongo_one_running_chat_per_session_and_fencing(mongo_db):
    """Prove mutual exclusion on MongoDB: active run leases fence concurrent claims."""
    repo = SessionRepository(mongo_db)
    now = datetime.now(timezone.utc)

    session = await repo.create_adhoc(
        actor_id="operator-2",
        scope=SessionScope(type=ScopeType.SYSTEM),
        now=now,
        source=ActorSource.WEB,
    )

    # Worker 1 claims run
    claim1 = await repo.claim_run(session.id, "worker-1", now, lease_seconds=300)
    assert claim1.run.id is not None
    assert claim1.run.claim_token is not None

    # Worker 2 attempts concurrent claim -> SessionBusyError
    with pytest.raises(SessionBusyError):
        await repo.claim_run(session.id, "worker-2", now, lease_seconds=300)

    # Worker 1 finishes run with correct claim token
    from k8s_incident_agent.chat_sessions.domain import ChatRunState
    finished = await repo.finish_run(claim1.run.id, claim1.run.claim_token, ChatRunState.COMPLETED, now)
    assert finished is True

    # Stale claim token cannot finish again
    stale_finished = await repo.finish_run(claim1.run.id, "stale-token", ChatRunState.COMPLETED, now)
    assert stale_finished is False


@pytest.mark.mongo
@pytest.mark.asyncio
async def test_mongo_maintenance_claim_batches_and_recovery(mongo_db):
    """Prove MongoDB maintenance claim fencing, batch claiming, and title retry."""
    repo = SessionRepository(mongo_db)
    now = datetime.now(timezone.utc)

    session = await repo.create_adhoc(
        actor_id="operator-maint",
        scope=SessionScope(type=ScopeType.SYSTEM),
        now=now,
        source=ActorSource.WEB,
    )

    # Simulate pending title
    await mongo_db.chat_sessions.update_one(
        {"_id": session.id},
        {"$set": {"title_state": "PENDING", "title_available_at": now - timedelta(seconds=10)}},
    )

    # Claim pending titles
    claimed = await repo.claim_pending_titles("maint-worker", now, lease_seconds=10, limit=5)
    assert len(claimed) == 1
    assert claimed[0].id == session.id
    claim_token = claimed[0].claim_token

    # Complete title
    ok = await repo.complete_title(session.id, claim_token, "Generated Title", TitleSource.LLM, now)
    assert ok is True

    # Stale token returns False
    stale_ok = await repo.complete_title(session.id, "stale-claim-token", "Other Title", TitleSource.LLM, now)
    assert stale_ok is False


@pytest.mark.mongo
@pytest.mark.asyncio
async def test_mongo_callback_replay_cannot_consume_twice(mongo_db):
    """Prove idempotent consumption: a Telegram action callback cannot be consumed twice on MongoDB."""
    card_repo = TelegramActionCardRepository(mongo_db)
    now = datetime.now(timezone.utc)

    card = await card_repo.get_or_create_card(
        action_request_id="action-req-mongo-1",
        session_id=None,
        chat_id=2001,
        reply_to_message_id=None,
        desired_lock_version=1,
        now=now,
    )

    cb = await card_repo.create_callback(
        card.id,
        intent=CallbackIntent.APPROVE_CONFIRM,
        bound_user_id=3001,
        fingerprint="fingerprint-abc",
        expires_at=now + timedelta(hours=1),
        now=now,
    )

    # First consumption succeeds
    first = await card_repo.consume_callback(cb.id, user_id=3001, now=now)
    assert first.consumed_at is not None

    # Replay consumption fails with CallbackConsumed
    with pytest.raises(CallbackConsumed):
        await card_repo.consume_callback(cb.id, user_id=3001, now=now)
