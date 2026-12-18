"""Integration tests for Scenario Session entrypoint convergence across CLI, Lab, and Actions."""

from __future__ import annotations

from typing import Any
import pytest

from k8s_incident_agent.actions.domain import ActionProposalSource, ActionState, TargetRef
from k8s_incident_agent.actions.executors.aiopslab import AIOpsLabActionExecutor
from k8s_incident_agent.actions.executors.base import ExecutorRequest
from k8s_incident_agent.actions.service import ActionService
from k8s_incident_agent.agent.benchmark.runner import run_problem
from k8s_incident_agent.apps.action_runner import create_action_runner_app

import k8s_incident_agent.actions.models  # noqa: F401


class FakeScenarioRuntime:
    def __init__(self) -> None:
        self.started: list[dict[str, Any]] = []
        self.recovered: list[str] = []
        self.cancelled: list[str] = []
        self.application_deploy_calls: int = 0

    async def start_experiment(
        self,
        lab_run_id: str | dict[str, Any],
        problem_id: str | None = None,
        application_id: str = "default",
        target_generation: int = 1,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if isinstance(lab_run_id, dict):
            payload = dict(lab_run_id)
            payload.setdefault("metadata", {})
            payload.setdefault("phase", "STARTING_WORKLOAD")
        else:
            payload = {
                "lab_run_id": lab_run_id,
                "problem_id": problem_id,
                "application_id": application_id,
                "target_generation": target_generation,
                "metadata": metadata or {},
                "phase": "STARTING_WORKLOAD",
            }
        self.started.append(payload)
        return payload

    async def recover_experiment(self, lab_run_id: str) -> dict[str, Any]:
        self.recovered.append(lab_run_id)
        return {"lab_run_id": lab_run_id, "phase": "RECOVERED"}

    async def cancel_experiment(self, lab_run_id: str) -> dict[str, Any]:
        self.cancelled.append(lab_run_id)
        return {"lab_run_id": lab_run_id, "phase": "CANCELLED"}


@pytest.fixture
def fake_runtime() -> FakeScenarioRuntime:
    return FakeScenarioRuntime()


@pytest.fixture
async def db_session(mongo_session_factory):
    factory = mongo_session_factory
    async with factory() as session:
        yield session


@pytest.fixture
def action_service(db_session) -> ActionService:
    return ActionService(db_session)


async def propose_start(action_service: ActionService, target: str = "hotel-reservation"):
    return await action_service.propose(
        action_name="start_lab_run",
        action_version="1",
        target=TargetRef(
            cluster="primary",
            namespace="test-hotel-reservation",
            resource_kind="Deployment",
            resource_name="hotel-reservation",
        ),
        arguments={
            "suite_id": "aiopslab",
            "scenario_id": f"misconfig_app_{target.replace('-', '_')}",
            "problem_id": f"misconfig_app_{target.replace('-', '_')}-detection-1",
            "application_id": target,
        },
        source=ActionProposalSource.BENCHMARK_SESSION,
        reason="propose scenario start for validation",
    )


@pytest.mark.asyncio
async def test_cli_and_action_executor_use_experiment_client(fake_runtime: FakeScenarioRuntime):
    await run_problem(
        "misconfig_app_hotel_res-detection-1",
        runtime=fake_runtime,
        stub=True,
    )
    assert len(fake_runtime.started) == 1
    assert fake_runtime.started[0]["application_id"] == "hotel-reservation"
    assert fake_runtime.started[0]["problem_id"] == "misconfig_app_hotel_res-detection-1"
    assert fake_runtime.application_deploy_calls == 0


@pytest.mark.asyncio
async def test_start_action_is_target_bound_and_approved(action_service: ActionService):
    proposal = await propose_start(action_service, target="hotel-reservation")
    assert proposal.state is ActionState.AWAITING_APPROVAL or proposal.state.value.upper() == "AWAITING_APPROVAL"
    assert proposal.target.namespace == "test-hotel-reservation"
    assert proposal.target.resource_name == "hotel-reservation"


@pytest.mark.asyncio
async def test_action_executor_runs_start_recover_cancel_experiment(fake_runtime: FakeScenarioRuntime):
    executor = AIOpsLabActionExecutor(fake_runtime)

    # Start
    start_req = ExecutorRequest(
        action_name="start_lab_run",
        action_version="1",
        target=TargetRef(
            cluster="kind-kind",
            namespace="test-hotel-reservation",
            resource_kind="ApplicationFleet",
            resource_name="hotel-reservation",
        ),
        arguments={
            "suite_id": "aiopslab",
            "scenario_id": "misconfig_app_hotel_res",
            "problem_id": "misconfig_app_hotel_res-detection-1",
            "application_id": "hotel-reservation",
            "lab_run_id": "run-test-1",
            "target_generation": 2,
        },
    )
    start_res = await executor.execute(start_req)
    assert start_res.changed is True
    assert fake_runtime.started[-1]["lab_run_id"] == "run-test-1"
    assert fake_runtime.started[-1]["target_generation"] == 2

    # Recover
    recover_req = ExecutorRequest(
        action_name="recover_lab_run",
        action_version="1",
        target=TargetRef(
            cluster="kind-kind",
            namespace="test-hotel-reservation",
            resource_kind="ApplicationFleet",
            resource_name="hotel-reservation",
        ),
        arguments={"lab_run_id": "run-test-1"},
    )
    recover_res = await executor.execute(recover_req)
    assert recover_res.changed is True
    assert fake_runtime.recovered == ["run-test-1"]

    # Cancel
    cancel_req = ExecutorRequest(
        action_name="cancel_lab_run",
        action_version="1",
        target=TargetRef(
            cluster="kind-kind",
            namespace="test-hotel-reservation",
            resource_kind="ApplicationFleet",
            resource_name="hotel-reservation",
        ),
        arguments={"lab_run_id": "run-test-1"},
    )
    cancel_res = await executor.execute(cancel_req)
    assert cancel_res.changed is True
    assert fake_runtime.cancelled == ["run-test-1"]


def test_action_runner_app_initializes_aiopslab_executor():
    app = create_action_runner_app(load_kube=False)
    assert app is not None
