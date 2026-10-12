from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from aiops_its.actions.domain import ActionState
from aiops_its.actions.service import ActionService
from aiops_its.agent.benchmark import (
    BenchmarkAction,
    AiopsItsBenchmarkAgent,
)
from aiops_its.agent.benchmark.approval import WAIT_FOR_APPROVAL

import aiops_its.actions.models  # noqa: F401


@pytest.fixture
async def session(mongo_session_factory):
    factory = mongo_session_factory
    async with factory() as session:
        yield session


@pytest.mark.parametrize(
    ("family", "action"),
    [
        ("detection", BenchmarkAction("submit", args=("Yes",))),
        ("localization", BenchmarkAction("submit", args=(["user-service"],))),
        (
            "analysis",
            BenchmarkAction(
                "submit",
                args=({"system_level": "Application", "fault_type": "Misconfiguration"},),
            ),
        ),
        ("mitigation", BenchmarkAction("submit")),
    ],
)
@pytest.mark.asyncio
async def test_every_task_family_submission_pauses_for_approval(session, family, action):
    service = ActionService(session)
    service.runner = AsyncMock()

    async def decision(observation, state):
        return action

    agent = AiopsItsBenchmarkAgent(
        decision,
        {"submit": "Submit", "get_logs": "Read logs"},
        problem_id="user-service",
        task_family=family,
        session_id=f"session-{family}",
        action_service=service,
        namespace="test-hotel-reservation",
        advertised_components=["user-service"],
    )
    agent.session.verified = True

    rendered = await agent.get_action("ready to submit")
    assert rendered == WAIT_FOR_APPROVAL
    assert agent.pending_action_id is not None
    stored = await service.get(agent.pending_action_id)
    assert stored.state is ActionState.AWAITING_APPROVAL
    service.runner.execute.assert_not_called()
