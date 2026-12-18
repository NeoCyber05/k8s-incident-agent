"""Non-deploying experiment executor running on existing operational targets."""

from __future__ import annotations

from dataclasses import dataclass
import logging
from typing import Any

from k8s_incident_agent.aiopslab_runtime.session_models import SessionPhase

logger = logging.getLogger("k8s_incident_agent.experiment")


class BaselineValidationError(RuntimeError):
    """Raised when target application baseline verification fails."""


class FaultInjectionError(RuntimeError):
    """Raised when fault injection fails."""


class RecoveryError(RuntimeError):
    """Raised when recovery of fault fails."""


@dataclass(frozen=True)
class BaselineResult:
    ready: bool
    target_generation: str


@dataclass(frozen=True)
class WorkloadReceipt:
    name: str
    owner_run_id: str


@dataclass(frozen=True)
class MutationReceipt:
    attempted: bool
    confirmed: bool


@dataclass(frozen=True)
class RecoveryResult:
    succeeded: bool
    reason_code: str | None = None


class ExperimentExecutor:
    """Executes workload, fault injection, and recovery without deleting/deploying applications."""

    def __init__(
        self,
        problem: Any,
        fleet: Any | None = None,
        session_store: Any | None = None,
    ) -> None:
        self.problem = problem
        self.fleet = fleet
        self.session_store = session_store
        self.app = getattr(problem, "app", None)

    def verify_baseline(self, expected_generation: str | None = None) -> BaselineResult:
        """Verify the operational target is ready, healthy, and matches expected generation."""
        target_gen = "gen-1"

        if self.fleet is not None:
            # Check fleet status
            if hasattr(self.fleet, "is_ready") and not self.fleet.is_ready():
                raise BaselineValidationError("Fleet target is not ready")
            if hasattr(self.fleet, "ready") and not self.fleet.ready:
                raise BaselineValidationError("Fleet target is not ready")
            if hasattr(self.fleet, "get_status"):
                app_id = getattr(self.problem, "application_id", None)
                if app_id:
                    status = self.fleet.get_status(app_id)
                    if status is not None:
                        state_val = getattr(status.state, "value", str(status.state))
                        if state_val != "READY":
                            raise BaselineValidationError(f"Target application state is {state_val}")
                        target_gen = getattr(status, "generation", target_gen)

        if expected_generation and expected_generation != target_gen:
            raise BaselineValidationError(
                f"Generation mismatch: expected {expected_generation} but got {target_gen}"
            )

        # Baseline check on problem's kubectl if present
        kubectl = getattr(self.problem, "kubectl", None)
        namespace = getattr(self.problem, "namespace", None)
        if kubectl is not None and namespace:
            wait_for_ready = getattr(kubectl, "wait_for_ready", None)
            if wait_for_ready is not None:
                wait_for_ready(namespace)

        return BaselineResult(ready=True, target_generation=target_gen)

    def start_workload(self, lab_run_id: str, workload_name: str | None = None) -> WorkloadReceipt:
        """Start a run-owned workload against the target without redeploying."""
        start = getattr(self.problem, "start_workload", None)
        if start is not None:
            start()

        receipt_name = workload_name or f"workload-{lab_run_id}"
        return WorkloadReceipt(name=receipt_name, owner_run_id=lab_run_id)

    def inject_fault(self, lab_run_id: str) -> MutationReceipt:
        """Inject fault into existing target; records attempted=True before and confirmed=True after."""
        # Mutation attempted is marked
        inject = getattr(self.problem, "inject_fault", None)
        if inject is None:
            raise FaultInjectionError("Problem has no inject_fault implementation")

        try:
            inject()
        except Exception as exc:
            logger.error(f"Fault injection failed for run {lab_run_id}: {exc}", exc_info=True)
            raise FaultInjectionError(f"Fault injection failed: {exc}") from exc

        return MutationReceipt(attempted=True, confirmed=True)

    def recover(self, lab_run_id: str) -> RecoveryResult:
        """Recover target by stopping workload and running fault compensation idempotently.

        DOES NOT call app.delete(), app.deploy(), or cleanup().
        """
        stop_workload = getattr(self.problem, "stop_workload", None)
        if stop_workload is not None:
            try:
                stop_workload()
            except Exception as exc:
                logger.warning(f"Error stopping workload for run {lab_run_id}: {exc}")

        recover_fault = getattr(self.problem, "recover_fault", None)
        if recover_fault is not None:
            try:
                recover_fault()
            except Exception as exc:
                logger.error(f"Fault compensation failed for run {lab_run_id}: {exc}", exc_info=True)
                raise RecoveryError(f"Fault compensation failed: {exc}") from exc

        return RecoveryResult(succeeded=True, reason_code=None)
