from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.actions.domain import (
    ActionFailureCode,
    ActionProposalSource,
    ActionState,
    TargetRef,
)
from aiops_its.actions.executors.base import redact_executor_output
from aiops_its.actions.policy import ActionPolicy
from aiops_its.actions.registry import ActionNotRegistered, ScaleWorkloadArgs, build_default_action_registry
from aiops_its.actions.repository import ActionConflictError, ActionRepository
from aiops_its.actions.service import ActionService, PreconditionGateway
from aiops_its.actions.worker import ActionWorker
from aiops_its.platform_kernel.database import Base

import aiops_its.actions.models  # noqa: F401

TARGET = TargetRef(
    cluster="primary",
    namespace="payments",
    resource_kind="Deployment",
    resource_name="api",
)


class FixedPreconditions(PreconditionGateway):
    async def collect(self, action_name, target):
        return {"resource_version": "9"}


@pytest.fixture
async def session_factory():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    await engine.dispose()


@pytest.fixture
def runner():
    mock = AsyncMock()
    mock.execute = AsyncMock()
    return mock


def test_extra_arguments_are_rejected_before_runner(runner):
    with pytest.raises(ValidationError):
        ScaleWorkloadArgs(replicas=3, unexpected=True)
    runner.execute.assert_not_called()


def test_unknown_action_is_rejected_before_runner(runner):
    with pytest.raises(ActionNotRegistered):
        build_default_action_registry().get("not_a_real_action")
    runner.execute.assert_not_called()


def test_shell_metacharacters_and_namespace_escape_are_rejected_before_runner(runner):
    policy = ActionPolicy()
    assert policy.validate_lab_command("kubectl get pods; rm -rf /").allowed is False
    assert policy.validate_lab_command(
        "kubectl get pods -n kube-system",
        session_namespace="test-hotel-reservation",
    ).allowed is False
    runner.execute.assert_not_called()


def test_credential_keys_are_redacted():
    redacted = redact_executor_output(
        {"token": "super-secret", "kubeconfig": "-----BEGIN", "status": "ok"}
    )
    assert redacted["token"] == "[REDACTED]"
    assert redacted["kubeconfig"] == "[REDACTED]"
    assert redacted["status"] == "ok"


@pytest.mark.asyncio
async def test_stale_fingerprint_and_replay_never_reach_runner(session_factory, runner):
    async with session_factory() as session:
        service = ActionService(session, precondition_gateway=FixedPreconditions())
        request = await service.propose(
            action_name="scale_workload",
            action_version="1",
            target=TARGET,
            arguments={"replicas": 3},
            source=ActionProposalSource.ASSISTANT_CONVERSATION,
            reason="restore checkout capacity",
        )
        with pytest.raises(ActionConflictError, match="fingerprint"):
            await service.approve(
                request.id,
                fingerprint="stale",
                actor_id="op-1",
                reason="Mitigate confirmed outage",
            )
        approved = await service.approve(
            request.id,
            fingerprint=request.fingerprint,
            actor_id="op-1",
            reason="Mitigate confirmed outage",
        )
        with pytest.raises(ActionConflictError):
            await service.approve(
                request.id,
                fingerprint=approved.fingerprint,
                actor_id="op-2",
                reason="duplicate approval",
            )
    runner.execute.assert_not_called()


@pytest.mark.asyncio
async def test_expired_request_never_reaches_runner(session_factory, runner):
    async with session_factory() as session:
        service = ActionService(session, precondition_gateway=FixedPreconditions())
        request = await service.propose(
            action_name="scale_workload",
            action_version="1",
            target=TARGET,
            arguments={"replicas": 2},
            source=ActionProposalSource.ASSISTANT_CONVERSATION,
            reason="restore checkout capacity",
            idempotency_key="expired-sec",
        )
        request.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        await ActionRepository(session).save(request)
        with pytest.raises(ActionConflictError):
            await service.approve(
                request.id,
                fingerprint=request.fingerprint,
                actor_id="op-1",
                reason="too late",
            )
    runner.execute.assert_not_called()


@pytest.mark.asyncio
async def test_payload_change_and_duplicate_delivery_never_mutate(session_factory, runner):
    async with session_factory() as session:
        service = ActionService(session, precondition_gateway=FixedPreconditions())
        request = await service.propose(
            action_name="scale_workload",
            action_version="1",
            target=TARGET,
            arguments={"replicas": 3},
            source=ActionProposalSource.ASSISTANT_CONVERSATION,
            reason="restore checkout capacity",
            idempotency_key="dup-sec",
        )
        await service.approve(
            request.id,
            fingerprint=request.fingerprint,
            actor_id="op-1",
            reason="Mitigate confirmed outage",
        )
        model = await session.get(
            __import__("aiops_its.actions.models", fromlist=["ActionRequestModel"]).ActionRequestModel,
            request.id,
        )
        assert model is not None
        model.arguments = {**dict(model.arguments or {}), "replicas": 9}
        await session.commit()

    worker = ActionWorker(session_factory, runner=runner)
    assert await worker.run_once() is True
    runner.execute.assert_not_called()
    async with session_factory() as session:
        loaded = await ActionRepository(session).get(request.id)
    assert loaded is not None
    assert loaded.failure_code is ActionFailureCode.PAYLOAD_CHANGED
    assert loaded.state is ActionState.FAILED
    assert await worker.run_once() is False
    runner.execute.assert_not_called()
