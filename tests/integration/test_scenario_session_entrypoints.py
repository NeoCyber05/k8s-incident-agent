"""Integration tests for Scenario Session entrypoint convergence across CLI, Lab, and Actions."""

from __future__ import annotations

from typing import Any
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.actions.domain import ActionProposalSource, ActionState, TargetRef
from aiops_its.actions.executors.aiopslab import AIOpsLabActionExecutor
from aiops_its.actions.executors.base import ExecutorRequest
from aiops_its.actions.service import ActionService
from aiops_its.agent.benchmark.runner import run_problem
from aiops_its.apps.action_runner import create_action_runner_app
from aiops_its.platform_kernel.database import Base

import aiops_its.actions.models  # noqa: F401


class FakeScenarioRuntime:
    def __init__(self) -> None:
        self.started: list[dict[str, Any]] = []
        self.recovered: list[str] = []
        self.cancelled: list[str] = []
        self.application_deploy_calls: int = 0

    async def start_experiment(
        self,
        lab_run_id: str,
        problem_id: str,
        application_id: str = "default",
        target_generation: int = 1,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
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
async def db_session():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        yield session
    await engine.dispose()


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
