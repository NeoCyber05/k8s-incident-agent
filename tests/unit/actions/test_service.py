from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.actions.domain import (
    ActionProposalSource,
    ActionState,
    TargetRef,
    canonical_fingerprint,
)
from aiops_its.actions.registry import ActionNotRegistered
from aiops_its.actions.service import ActionService, PreconditionGateway
from aiops_its.platform_kernel.database import Base

import aiops_its.actions.models  # noqa: F401

TARGET = TargetRef(
    cluster="primary",
    namespace="payments",
    resource_kind="Deployment",
    resource_name="api",
)
SOURCE = ActionProposalSource.ASSISTANT_CONVERSATION


class FixedPreconditions(PreconditionGateway):
    async def collect(self, action_name, target):
        return {"resource_version": "9"}


@pytest.fixture
async def session():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        yield session
    await engine.dispose()


@pytest.fixture
def service(session):
    return ActionService(session, precondition_gateway=FixedPreconditions())


@pytest.mark.asyncio
async def test_propose_validates_then_persists_awaiting_approval(service):
    request = await service.propose(
        action_name="scale_workload",
        action_version="1",
        target=TARGET,
        arguments={"replicas": 3},
        source=SOURCE,
    )
    assert request.state is ActionState.AWAITING_APPROVAL
    assert request.fingerprint == canonical_fingerprint(
        "scale_workload", "1", TARGET, {"replicas": 3}, request.preconditions
    )


@pytest.mark.asyncio
async def test_unmapped_suggestion_is_not_executable(service):
    with pytest.raises(ActionNotRegistered):
        await service.propose(
            action_name="run_random_command",
            action_version="1",
            target=TARGET,
            arguments={},
            source=SOURCE,
        )
