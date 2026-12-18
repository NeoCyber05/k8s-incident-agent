"""Unit tests for ExperimentManager: concurrency, idempotency, and orphan recovery."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
import pytest

from k8s_incident_agent.aiopslab_runtime.experiment import BaselineResult, MutationReceipt, RecoveryResult, WorkloadReceipt
from k8s_incident_agent.aiopslab_runtime.experiment_manager import (
    ExperimentManager,
    ExperimentStartRequest,
    TargetNotReadyError,
)
from k8s_incident_agent.aiopslab_runtime.session_models import SessionPhase, SessionReceipt
from k8s_incident_agent.aiopslab_runtime.session_store import (
    SessionLeaseConflict,
    SessionReceiptStore,
)


class FakeProblemExecutor:
    def __init__(self) -> None:
        self.verify_calls = 0
        self.start_calls = 0
        self.inject_calls = 0
        self.recover_calls: list[str] = []

    def verify_baseline(self, expected_generation: str | None = None) -> BaselineResult:
        self.verify_calls += 1
        return BaselineResult(ready=True, target_generation=expected_generation or "gen-1")

    def start_workload(self, lab_run_id: str) -> WorkloadReceipt:
        self.start_calls += 1
        return WorkloadReceipt(name=f"wl-{lab_run_id}", owner_run_id=lab_run_id)

    def inject_fault(self, lab_run_id: str) -> MutationReceipt:
        self.inject_calls += 1
        return MutationReceipt(attempted=True, confirmed=True)

    def recover(self, lab_run_id: str) -> RecoveryResult:
        self.recover_calls.append(lab_run_id)
        return RecoveryResult(succeeded=True, reason_code=None)


class FakeFleet:
    def __init__(self, ready: bool = True) -> None:
        self._ready = ready

    def is_ready(self) -> bool:
        return self._ready


@pytest.fixture
def store() -> SessionReceiptStore:
    return SessionReceiptStore(in_memory=True)


@pytest.fixture
def executor() -> FakeProblemExecutor:
    return FakeProblemExecutor()


@pytest.fixture
def manager(store: SessionReceiptStore, executor: FakeProblemExecutor) -> ExperimentManager:
    return ExperimentManager(
        store=store,
        executor_factory=lambda pid: executor,
        fleet=FakeFleet(ready=True),
    )


def request_for(run_id: str) -> ExperimentStartRequest:
    return ExperimentStartRequest(
        lab_run_id=run_id,
        application_id="hotel-reservation",
        problem_id="misconfig-1",
        namespace="test-hotel-reservation",
        ttl_seconds=60,
    )


@pytest.mark.asyncio
async def test_duplicate_start_returns_same_receipt(
    manager: ExperimentManager, executor: FakeProblemExecutor
) -> None:
    first = await manager.start(request_for("run-1"))
    second = await manager.start(request_for("run-1"))

    assert second.lab_run_id == first.lab_run_id
    assert second.phase == first.phase
    assert executor.start_calls == 1
    assert executor.inject_calls == 1


@pytest.mark.asyncio
async def test_duplicate_start_different_app_raises_conflict(manager: ExperimentManager) -> None:
    await manager.start(request_for("run-1"))

    different_request = ExperimentStartRequest(
        lab_run_id="run-1",
        application_id="social-network",
        problem_id="misconfig-2",
        namespace="test-social-network",
    )
    with pytest.raises(SessionLeaseConflict, match="differ"):
        await manager.start(different_request)


@pytest.mark.asyncio
async def test_startup_recovers_expired_mutation(
    manager: ExperimentManager, store: SessionReceiptStore, executor: FakeProblemExecutor
) -> None:
    expired = datetime.now(timezone.utc) - timedelta(seconds=100)
    store.seed(
        SessionReceipt(
            lab_run_id="run-expired",
            application_id="hotel-reservation",
            namespace="test-hotel-reservation",
            phase=SessionPhase.FAULT_ACTIVE.value,
            workload_name="wl-1",
            mutation_attempted=True,
            mutation_confirmed=True,
            recovery_status="PENDING",
            lease_expires_at=expired,
            updated_at=expired,
        )
    )

    recovered = await manager.reconcile_orphans()
    assert recovered == ["run-expired"]
    assert executor.recover_calls == ["run-expired"]

    final_receipt = await store.get("run-expired")
    assert final_receipt is not None
    assert final_receipt.phase == SessionPhase.RECOVERED.value
    assert final_receipt.recovery_status == "SUCCEEDED"


@pytest.mark.asyncio
async def test_cancel_recovers_if_mutation_attempted(
    manager: ExperimentManager, executor: FakeProblemExecutor
) -> None:
    receipt = await manager.start(request_for("run-1"))
    assert receipt.mutation_attempted is True

    cancelled = await manager.cancel("run-1")
    assert cancelled.phase == SessionPhase.CANCELLED.value
    assert cancelled.recovery_status == "SUCCEEDED"
    assert "run-1" in executor.recover_calls


@pytest.mark.asyncio
async def test_start_rejects_when_fleet_not_ready(store: SessionReceiptStore) -> None:
    not_ready_manager = ExperimentManager(
        store=store,
        fleet=FakeFleet(ready=False),
    )
    with pytest.raises(TargetNotReadyError):
        await not_ready_manager.start(request_for("run-not-ready"))
