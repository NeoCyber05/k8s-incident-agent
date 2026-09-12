from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.actions.domain import (
    ActionFailureCode,
    ActionProposalSource,
    ActionState,
    TargetRef,
)
from aiops_its.actions.executors.base import ExecutorResult
from aiops_its.actions.models import ActionRequestModel
from aiops_its.actions.repository import ActionRepository
from aiops_its.actions.service import ActionService, PreconditionGateway
from aiops_its.actions.worker import ActionWorker, VerificationResult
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
    mock.execute = AsyncMock(
        return_value=ExecutorResult(
            changed=True, identity={"name": "api", "kind": "Deployment"}
        )
    )
    return mock


async def approved_request(session_factory):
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
        return await service.approve(
            request.id,
            fingerprint=request.fingerprint,
            actor_id="op-1",
            reason="Mitigate confirmed outage",
        )


async def mutate_persisted_arguments_for_attack(repo: ActionRepository, request_id: str) -> None:
    model = await repo.session.get(ActionRequestModel, request_id)
    assert model is not None
    model.arguments = {**dict(model.arguments or {}), "replicas": 9}
    await repo.session.commit()


@pytest.mark.asyncio
async def test_worker_rechecks_fingerprint_and_policy_before_runner(session_factory, runner):
    repo = None
    request = await approved_request(session_factory)
    async with session_factory() as session:
        repo = ActionRepository(session)
        await mutate_persisted_arguments_for_attack(repo, request.id)
    worker = ActionWorker(session_factory, runner=runner)
    assert await worker.run_once() is True
    runner.execute.assert_not_awaited()
    async with session_factory() as session:
        loaded = await ActionRepository(session).get(request.id)
    assert loaded is not None
    assert loaded.failure_code == ActionFailureCode.PAYLOAD_CHANGED


@pytest.mark.asyncio
async def test_worker_marks_inconclusive_when_mutation_succeeds_without_evidence(
    session_factory, runner
):
    await approved_request(session_factory)
    verifier = AsyncMock()
    verifier.verify = AsyncMock(
        return_value=VerificationResult(conclusive=False, succeeded=False, evidence=[])
    )
    worker = ActionWorker(session_factory, runner=runner, verifier=verifier)
    await worker.run_once()
    last = await worker.last_request()
    assert last is not None
    assert last.state is ActionState.INCONCLUSIVE
