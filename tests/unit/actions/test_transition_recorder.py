from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.actions.domain import (
    ActionProposalSource,
    ActionRequest,
    ActionState,
    TargetRef,
)
from aiops_its.actions.models import ActionAuditModel, ActionRequestModel
from aiops_its.actions.repository import ActionRepository
from aiops_its.actions.service import ActionService
from aiops_its.actions.transitions import (
    ActionTransitionRecorder,
    NoopActionTransitionRecorder,
)
from aiops_its.platform_kernel.database import Base
from tests.unit.actions.test_domain import make_request

import aiops_its.actions.models  # noqa: F401

FROZEN_NOW = datetime(2026, 9, 10, 12, 0, tzinfo=timezone.utc)
TARGET = TargetRef(
    cluster="primary",
    namespace="payments",
    resource_kind="Deployment",
    resource_name="api",
)


@pytest.fixture
async def session(monkeypatch):
    monkeypatch.setattr("aiops_its.actions.repository._utcnow", lambda: FROZEN_NOW)
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        yield session
    await engine.dispose()


class FailingRecorder:
    async def record(self, session, request: ActionRequest) -> None:
        raise RuntimeError("schedule failed")


@pytest.mark.asyncio
async def test_noop_recorder_does_nothing(session):
    recorder = NoopActionTransitionRecorder()
    request = make_request()
    await recorder.record(session, request)


@pytest.mark.asyncio
async def test_repository_invokes_recorder_on_create(session):
    recorder = AsyncMock(spec=ActionTransitionRecorder)
    repo = ActionRepository(session, transition_recorder=recorder)
    req = make_request()
    created = await repo.create(req)

    recorder.record.assert_awaited_once_with(session, req)
    assert created.id == req.id


@pytest.mark.asyncio
async def test_repository_invokes_recorder_on_idempotent_create(session):
    recorder = AsyncMock(spec=ActionTransitionRecorder)
    repo = ActionRepository(session, transition_recorder=recorder)
    req = make_request(idempotency_key="idemp-1")
    first = await repo.create(req)
    assert recorder.record.await_count == 1

    # Replay same idempotency key
    second = await repo.create(req)
    assert second.id == first.id
    assert recorder.record.await_count == 2
    recorder.record.assert_awaited_with(session, second)


@pytest.mark.asyncio
async def test_repository_invokes_recorder_on_decide_and_cancel(session):
    recorder = AsyncMock(spec=ActionTransitionRecorder)
    repo = ActionRepository(session, transition_recorder=recorder)

    req = make_request(idempotency_key="idemp-decide")
    req.transition_to(ActionState.AWAITING_APPROVAL)
    created = await repo.create(req)
    recorder.record.reset_mock()

    approved = await repo.decide(
        created.id,
        decision="approved",
        fingerprint=created.fingerprint,
        actor_id="op-1",
        reason="looks good",
    )
    assert approved.state == ActionState.APPROVED
    recorder.record.assert_awaited_once_with(session, approved)
    recorder.record.reset_mock()

    # Create another request to test cancel
    req2 = make_request(idempotency_key="idemp-cancel")
    req2.transition_to(ActionState.AWAITING_APPROVAL)
    created2 = await repo.create(req2)
    recorder.record.reset_mock()

    cancelled = await repo.cancel(created2.id, actor_id="op-1", reason="not needed")
    assert cancelled.state == ActionState.CANCELLED
    recorder.record.assert_awaited_once_with(session, cancelled)


@pytest.mark.asyncio
async def test_repository_invokes_recorder_on_save(session):
    recorder = AsyncMock(spec=ActionTransitionRecorder)
    repo = ActionRepository(session, transition_recorder=recorder)

    req = make_request()
    req.transition_to(ActionState.AWAITING_APPROVAL)
    req.transition_to(ActionState.APPROVED)
    created = await repo.create(req)
    recorder.record.reset_mock()

    created.transition_to(ActionState.EXECUTING)
    saved = await repo.save(created)
    recorder.record.assert_awaited_once_with(session, created)
    assert saved.state == ActionState.EXECUTING


@pytest.mark.asyncio
async def test_recorder_failure_rolls_back_action_transition(session):
    # Propose first with default/noop service
    initial_service = ActionService(session)
    req = await initial_service.propose(
        action_name="scale_workload",
        action_version="1",
        target=TARGET,
        arguments={"replicas": 3},
        source=ActionProposalSource.ASSISTANT_CONVERSATION,
        reason="restore checkout capacity",
    )
    assert req.state == ActionState.AWAITING_APPROVAL

    # Now attempt to approve using service with FailingRecorder
    service = ActionService(session, transition_recorder=FailingRecorder())
    with pytest.raises(RuntimeError, match="schedule failed"):
        await service.approve(
            req.id,
            fingerprint=req.fingerprint,
            actor_id="telegram:3002",
            reason="Approved via Telegram action card",
        )

    # The transition must have been rolled back
    loaded = await ActionRepository(session).get(req.id)
    assert loaded is not None
    assert loaded.state is ActionState.AWAITING_APPROVAL
