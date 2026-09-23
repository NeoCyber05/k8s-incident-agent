from __future__ import annotations

from datetime import datetime, timezone
import uuid

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.actions.domain import ActionProposalSource, ActionState, TargetRef
from aiops_its.actions.repository import ActionRepository
from aiops_its.actions.service import ActionService
from aiops_its.chat_sessions.domain import (
    BindingKind,
    IncidentStatus,
    ScopeType,
    SessionKind,
    SessionScope,
    SessionStatus,
    TitleSource,
    TitleState,
)
from aiops_its.chat_sessions.persistence import (
    ChatChannelBindingModel,
    ChatSessionModel,
    IncidentCaseModel,
)
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.database import Base
from aiops_its.telegram_chat.action_integration import (
    TelegramActionTransitionRecorder,
    build_runtime_action_service,
)
from aiops_its.telegram_chat.action_models import TelegramActionCardModel
from aiops_its.telegram_chat.action_repository import TelegramActionCardRepository
from aiops_its.telegram_chat.persistence import TelegramChatTargetModel

import aiops_its.actions.models  # noqa: F401
import aiops_its.chat_sessions.persistence  # noqa: F401
import aiops_its.telegram_chat.action_models  # noqa: F401
import aiops_its.telegram_chat.persistence  # noqa: F401

TARGET = TargetRef(
    cluster="primary",
    namespace="payments",
    resource_kind="Deployment",
    resource_name="api",
)


@pytest.fixture
async def session_factory(monkeypatch):
    monkeypatch.setattr(settings, "TELEGRAM_ALLOWED_CHAT_IDS", "2001,2002")
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    await engine.dispose()


@pytest.fixture
async def session(session_factory):
    async with session_factory() as s:
        yield s


@pytest.mark.asyncio
async def test_telegram_session_proposal_schedules_card_in_same_transaction(session):
    # Setup adhoc chat session in telegram_chat_target
    session_id = str(uuid.uuid4())
    chat_session = ChatSessionModel(
        id=session_id,
        kind=SessionKind.ADHOC.value,
        status=SessionStatus.ACTIVE.value,
        title="Adhoc Ops Session",
        scope_type=ScopeType.TARGET.value,
        target_id="payments/api",
        created_by_source="TELEGRAM",
        created_by_actor_id="telegram:3001",
    )
    target = TelegramChatTargetModel(
        chat_id=2001,
        user_id=3001,
        target_id="payments/api",
        adhoc_session_id=session_id,
    )
    session.add(chat_session)
    session.add(target)
    await session.commit()

    service = build_runtime_action_service(session)
    request = await service.propose(
        action_name="scale_workload",
        action_version="1",
        target=TARGET,
        arguments={"replicas": 3},
        source=ActionProposalSource.ASSISTANT_CONVERSATION,
        reason="restore checkout capacity",
        source_correlation_ids={"session_id": session_id},
    )

    card = await TelegramActionCardRepository(session).get_for_action_chat(request.id, 2001)
    assert card is not None
    assert card.desired_action_lock_version == request.lock_version
    assert card.reply_to_message_id is None
    assert card.delivery_state == "PENDING"


@pytest.mark.asyncio
async def test_incident_session_proposal_schedules_card_with_reply_anchor(session):
    incident_id = str(uuid.uuid4())
    session_id = str(uuid.uuid4())
    incident = IncidentCaseModel(
        id=incident_id,
        correlation_key="payments:high-latency",
        title="High latency in payments",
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
        external_chat_id="2002",
        external_message_id="7777",
        binding_kind=BindingKind.ALERT_NOTIFICATION.value,
    )
    session.add(incident)
    session.add(chat_session)
    session.add(binding)
    await session.commit()

    service = build_runtime_action_service(session)
    # Propose with incident_id correlation
    request = await service.propose(
        action_name="scale_workload",
        action_version="1",
        target=TARGET,
        arguments={"replicas": 3},
        source=ActionProposalSource.ASSISTANT_CONVERSATION,
        reason="incident mitigation",
        source_correlation_ids={"incident_id": incident_id},
    )

    card = await TelegramActionCardRepository(session).get_for_action_chat(request.id, 2002)
    assert card is not None
    assert card.desired_action_lock_version == request.lock_version
    assert card.reply_to_message_id == 7777


@pytest.mark.asyncio
async def test_no_durable_correlation_does_not_broadcast(session):
    service = build_runtime_action_service(session)
    request = await service.propose(
        action_name="scale_workload",
        action_version="1",
        target=TARGET,
        arguments={"replicas": 3},
        source=ActionProposalSource.ASSISTANT_CONVERSATION,
        reason="manual trigger without chat",
        source_correlation_ids={},
    )

    repo = TelegramActionCardRepository(session)
    card1 = await repo.get_for_action_chat(request.id, 2001)
    card2 = await repo.get_for_action_chat(request.id, 2002)
    assert card1 is None
    assert card2 is None


@pytest.mark.asyncio
async def test_disallowed_chat_is_ignored(session, monkeypatch):
    monkeypatch.setattr(settings, "TELEGRAM_ALLOWED_CHAT_IDS", "9999")  # 2001 is not allowed
    session_id = str(uuid.uuid4())
    target = TelegramChatTargetModel(
        chat_id=2001,
        user_id=3001,
        target_id="payments/api",
        adhoc_session_id=session_id,
    )
    session.add(target)
    await session.commit()

    service = build_runtime_action_service(session)
    request = await service.propose(
        action_name="scale_workload",
        action_version="1",
        target=TARGET,
        arguments={"replicas": 3},
        source=ActionProposalSource.ASSISTANT_CONVERSATION,
        reason="test disallowed chat",
        source_correlation_ids={"session_id": session_id},
    )

    card = await TelegramActionCardRepository(session).get_for_action_chat(request.id, 2001)
    assert card is None


@pytest.mark.asyncio
async def test_raw_alert_fingerprint_never_creates_card(session):
    service = build_runtime_action_service(session)
    request = await service.propose(
        action_name="scale_workload",
        action_version="1",
        target=TARGET,
        arguments={"replicas": 3},
        source=ActionProposalSource.RCA_REPORT,
        reason="alert triggered",
        source_correlation_ids={"alert_fingerprint": "deadbeef1234"},
    )

    card = await TelegramActionCardRepository(session).get_for_action_chat(request.id, 2001)
    assert card is None


@pytest.mark.asyncio
async def test_subsequent_transitions_advance_desired_lock_version_and_reset_delivered(session):
    session_id = str(uuid.uuid4())
    target = TelegramChatTargetModel(
        chat_id=2001,
        user_id=3001,
        target_id="payments/api",
        adhoc_session_id=session_id,
    )
    session.add(target)
    await session.commit()

    service = build_runtime_action_service(session)
    request = await service.propose(
        action_name="scale_workload",
        action_version="1",
        target=TARGET,
        arguments={"replicas": 3},
        source=ActionProposalSource.ASSISTANT_CONVERSATION,
        reason="scale test",
        source_correlation_ids={"session_id": session_id},
    )

    card_repo = TelegramActionCardRepository(session)
    card = await card_repo.get_for_action_chat(request.id, 2001)
    assert card is not None
    assert card.desired_action_lock_version == 1

    # Simulate delivery
    card.rendered_action_lock_version = 1
    card.delivery_state = "DELIVERED"
    await session.commit()

    # Approve action -> lock_version becomes 2
    approved = await service.approve(
        request.id,
        fingerprint=request.fingerprint,
        actor_id="telegram:3002",
        reason="Approved via card",
    )
    assert approved.lock_version == 2

    # Refresh card from session
    card_after = await card_repo.get_for_action_chat(request.id, 2001)
    assert card_after is not None
    assert card_after.desired_action_lock_version == 2
    assert card_after.delivery_state == "PENDING"


@pytest.mark.asyncio
async def test_idempotent_replay_can_repair_missing_card(session):
    session_id = str(uuid.uuid4())
    target = TelegramChatTargetModel(
        chat_id=2001,
        user_id=3001,
        target_id="payments/api",
        adhoc_session_id=session_id,
    )
    session.add(target)
    await session.commit()

    # 1. Propose with default ActionService (Noop recorder) so no card is created
    noop_service = ActionService(session)
    request = await noop_service.propose(
        action_name="scale_workload",
        action_version="1",
        target=TARGET,
        arguments={"replicas": 3},
        source=ActionProposalSource.ASSISTANT_CONVERSATION,
        reason="scale test",
        source_correlation_ids={"session_id": session_id},
        idempotency_key="replay:key:1",
    )
    card_repo = TelegramActionCardRepository(session)
    card = await card_repo.get_for_action_chat(request.id, 2001)
    assert card is None

    # 2. Replay with build_runtime_action_service with same idempotency key
    runtime_service = build_runtime_action_service(session)
    replayed = await runtime_service.propose(
        action_name="scale_workload",
        action_version="1",
        target=TARGET,
        arguments={"replicas": 3},
        source=ActionProposalSource.ASSISTANT_CONVERSATION,
        reason="scale test",
        source_correlation_ids={"session_id": session_id},
        idempotency_key="replay:key:1",
    )
    assert replayed.id == request.id

    # Card must now be created
    card_repaired = await card_repo.get_for_action_chat(request.id, 2001)
    assert card_repaired is not None
    assert card_repaired.desired_action_lock_version == request.lock_version
