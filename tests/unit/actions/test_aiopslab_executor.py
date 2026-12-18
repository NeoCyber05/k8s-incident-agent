from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from k8s_incident_agent.actions.domain import TargetRef
from k8s_incident_agent.actions.executors.base import ExecutorRejected, ExecutorRequest
from k8s_incident_agent.actions.executors.aiopslab import AIOpsLabActionExecutor

TARGET = TargetRef(
    cluster="primary",
    namespace="test-hotel-reservation",
    resource_kind="Deployment",
    resource_name="user-service",
)


def make_executor_request(action_name, arguments=None, preconditions=None, **values):
    return ExecutorRequest(
        action_name=action_name,
        action_version=values.pop("action_version", "1"),
        target=values.pop("target", TARGET),
        arguments=dict(arguments or {}),
        preconditions=dict(preconditions or {}),
        **values,
    )


@pytest.fixture
def runtime():
    client = SimpleNamespace()
    client.start = AsyncMock(return_value={"run_id": "r-1", "state": "OBSERVING"})
    client.recover = AsyncMock(return_value={"run_id": "r-1", "state": "RECOVERING"})
    client.cancel = AsyncMock(return_value={"run_id": "r-1", "state": "CANCELLED"})
    client.exec_shell = AsyncMock(return_value={"exit_code": 0, "output": "ok"})
    client.submit = AsyncMock(return_value={"accepted": True})
    return client


@pytest.mark.asyncio
async def test_recover_calls_runtime_for_bound_run_only(runtime):
    result = await AIOpsLabActionExecutor(runtime).execute(
        make_executor_request("recover_lab_run", {"runtime_run_id": "r-1"})
    )
    runtime.recover.assert_awaited_once_with("r-1")
    assert result.changed is True


@pytest.mark.asyncio
async def test_shell_requires_policy_normalized_command(runtime):
    with pytest.raises(ExecutorRejected, match="normalized"):
        await AIOpsLabActionExecutor(runtime).execute(
            make_executor_request(
                "execute_lab_shell", {"command": "kubectl get pods; rm -rf /"}
            )
        )
    runtime.exec_shell.assert_not_called()


@pytest.mark.asyncio
async def test_start_uses_scenario_as_problem_id(runtime):
    result = await AIOpsLabActionExecutor(runtime).execute(
        make_executor_request(
            "start_lab_run",
            {"suite_id": "aiopslab", "scenario_id": "hotel-problem"},
        )
    )
    runtime.start.assert_awaited_once_with("hotel-problem")
    assert result.changed is True


@pytest.mark.asyncio
async def test_missing_session_capability_is_rejected(runtime):
    with pytest.raises(ExecutorRejected, match="capability"):
        await AIOpsLabActionExecutor(runtime).execute(
            make_executor_request(
                "recover_lab_run",
                {"runtime_run_id": "r-1"},
                session_capabilities=("get_logs",),
            )
        )
    runtime.recover.assert_not_called()
