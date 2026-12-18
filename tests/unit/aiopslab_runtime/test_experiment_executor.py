"""Unit tests for ExperimentExecutor verifying no-deploy and no-delete behaviors."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
import pytest

from k8s_incident_agent.aiopslab_runtime.experiment import (
    BaselineValidationError,
    ExperimentExecutor,
)


class FakeApplication:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def delete(self) -> None:
        self.calls.append("delete")

    def deploy(self) -> None:
        self.calls.append("deploy")

    def cleanup(self) -> None:
        self.calls.append("cleanup")


class FakeKubectl:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def wait_for_ready(self, namespace: str) -> None:
        self.calls.append(f"ready:{namespace}")


class FakeProblem:
    def __init__(self, app: FakeApplication | None = None) -> None:
        self.app = app or FakeApplication()
        self.kubectl = FakeKubectl()
        self.namespace = "test-hotel-reservation"
        self.application_id = "hotel-reservation"
        self.calls: list[str] = []

    def start_workload(self) -> None:
        self.calls.append("workload")

    def stop_workload(self) -> None:
        self.calls.append("stop")

    def inject_fault(self) -> None:
        self.calls.append("inject")

    def recover_fault(self) -> None:
        self.calls.append("recover")


@dataclass
class FakeFleetStatus:
    state: str
    generation: str = "gen-1"


class FakeFleet:
    def __init__(self, ready: bool = True, generation: str = "gen-1") -> None:
        self._ready = ready
        self._generation = generation

    def is_ready(self) -> bool:
        return self._ready

    def get_status(self, app_id: str) -> FakeFleetStatus:
        return FakeFleetStatus(state="READY" if self._ready else "DEGRADED", generation=self._generation)


def test_experiment_start_never_deploys_or_deletes_application() -> None:
    app = FakeApplication()
    problem = FakeProblem(app=app)
    executor = ExperimentExecutor(problem=problem, fleet=FakeFleet(ready=True))

    baseline = executor.verify_baseline()
    assert baseline.ready is True
    assert baseline.target_generation == "gen-1"

    workload = executor.start_workload("run-1")
    assert workload.owner_run_id == "run-1"

    mutation = executor.inject_fault("run-1")
    assert mutation.attempted is True
    assert mutation.confirmed is True

    # Crucial assertion: application delete and deploy must NEVER be called
    assert app.calls == []
    assert "delete" not in app.calls
    assert "deploy" not in app.calls
    assert "cleanup" not in app.calls


def test_recover_never_calls_app_delete_deploy_or_cleanup() -> None:
    app = FakeApplication()
    problem = FakeProblem(app=app)
    executor = ExperimentExecutor(problem=problem, fleet=FakeFleet(ready=True))

    recovery = executor.recover("run-1")
    assert recovery.succeeded is True
    assert "stop" in problem.calls
    assert "recover" in problem.calls

    # Verify no destructive calls were made
    assert app.calls == []
    assert "delete" not in app.calls
    assert "deploy" not in app.calls
    assert "cleanup" not in app.calls


def test_baseline_fails_if_fleet_degraded() -> None:
    problem = FakeProblem()
    executor = ExperimentExecutor(problem=problem, fleet=FakeFleet(ready=False))

    with pytest.raises(BaselineValidationError, match="not ready|DEGRADED"):
        executor.verify_baseline()


def test_baseline_fails_if_generation_mismatch() -> None:
    problem = FakeProblem()
    executor = ExperimentExecutor(problem=problem, fleet=FakeFleet(ready=True, generation="gen-1"))

    with pytest.raises(BaselineValidationError, match="Generation mismatch"):
        executor.verify_baseline(expected_generation="gen-99")
