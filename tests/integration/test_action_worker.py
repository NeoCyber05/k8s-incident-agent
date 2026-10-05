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
from aiops_its.actions.worker import (
    ActionWorker,
    ObservedChangeVerifier,
    RoutingVerifier,
    VerificationResult,
)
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


@pytest.mark.asyncio
async def test_worker_persists_verifying_state_to_database(session_factory, runner):
    req = await approved_request(session_factory)

    observed_state_during_verify = None

    async def mock_verify(request, result):
        nonlocal observed_state_during_verify
        async with session_factory() as session:
            loaded = await ActionRepository(session).get(request.id)
            if loaded:
                observed_state_during_verify = loaded.state
        return VerificationResult(conclusive=True, succeeded=True, evidence=["api"])

    verifier = AsyncMock()
    verifier.verify = AsyncMock(side_effect=mock_verify)

    worker = ActionWorker(session_factory, runner=runner, verifier=verifier)
    assert await worker.run_once() is True

    # Check that state was VERIFYING during verification call
    assert observed_state_during_verify is ActionState.VERIFYING

    # Check that audit log contains 'verifying'
    from aiops_its.actions.models import ActionAuditModel
    from sqlalchemy import select
    async with session_factory() as session:
        audits = (await session.scalars(
            select(ActionAuditModel)
            .where(ActionAuditModel.action_request_id == req.id)
            .order_by(ActionAuditModel.sequence)
        )).all()
        event_types = [a.event_type for a in audits]
        assert "verifying" in event_types


@pytest.mark.asyncio
async def test_worker_uses_transition_recorder(session_factory, runner):
    from aiops_its.actions.transitions import ActionTransitionRecorder
    recorder = AsyncMock(spec=ActionTransitionRecorder)

    await approved_request(session_factory)
    worker = ActionWorker(session_factory, runner=runner, transition_recorder=recorder)
    assert await worker.run_once() is True

    # Recorder should have been called for EXECUTING, VERIFYING, SUCCEEDED
    recorded_states = [call.args[1].state for call in recorder.record.await_args_list]
    assert ActionState.EXECUTING in recorded_states
    assert ActionState.VERIFYING in recorded_states
    assert ActionState.SUCCEEDED in recorded_states


@pytest.mark.asyncio
async def test_routing_verifier_uses_route_then_default(runner):
    routed = AsyncMock()
    routed.verify = AsyncMock(return_value=VerificationResult(conclusive=True, succeeded=False, evidence=["x"]))
    verifier = RoutingVerifier({"scale_workload": routed}, default=ObservedChangeVerifier())

    class Req:
        action_name = "scale_workload"
        id = "r1"

    result = await verifier.verify(Req(), ExecutorResult(changed=True))
    assert result.evidence == ["x"]
    Req.action_name = "other"
    result = await verifier.verify(Req(), ExecutorResult(changed=True, identity={"name": "api"}))
    assert result.succeeded and result.evidence == ["api"]


@pytest.mark.asyncio
async def test_worker_persists_verification_evidence(session_factory, runner):
    request = await approved_request(session_factory)
    verifier = AsyncMock()
    verifier.verify = AsyncMock(
        return_value=VerificationResult(conclusive=True, succeeded=False, evidence=["api: still 0/3 ready"])
    )
    worker = ActionWorker(session_factory, runner=runner, verifier=verifier)
    await worker.run_once()
    async with session_factory() as session:
        loaded = await ActionRepository(session).get(request.id)
    assert loaded.state is ActionState.FAILED
    assert loaded.failure_code == ActionFailureCode.VERIFICATION_FAILED
    assert loaded.execution.verification_evidence_refs == ("api: still 0/3 ready",)
    assert loaded.execution.completed_at is not None
