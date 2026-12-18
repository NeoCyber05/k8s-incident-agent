"""Durable Experiment Manager providing concurrency serialization and orphan recovery."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import logging
from typing import Any, Callable

from pydantic import BaseModel, Field

from k8s_incident_agent.aiopslab_runtime.experiment import (
    BaselineValidationError,
    ExperimentExecutor,
    FaultInjectionError,
    RecoveryError,
)
from k8s_incident_agent.aiopslab_runtime.session_models import (
    SessionPhase,
    SessionReceipt,
)
from k8s_incident_agent.aiopslab_runtime.session_store import (
    SessionLeaseConflict,
    SessionNotFoundError,
    SessionReceiptStore,
)

logger = logging.getLogger("k8s_incident_agent.experiment_manager")


class TargetNotReadyError(RuntimeError):
    """Raised when the target fleet is not ready for an experiment."""


class TargetGenerationMismatchError(RuntimeError):
    """Raised when target generation does not match expected generation."""


class ExperimentStartRequest(BaseModel):
    lab_run_id: str = Field(min_length=1)
    application_id: str = Field(min_length=1)
    problem_id: str = Field(min_length=1)
    target_generation: str | None = None
    namespace: str | None = None
    ttl_seconds: int = Field(default=60, gt=0)
    timeout_seconds: int = Field(default=300, gt=0)


class ExperimentManager:
    """Coordinates durable scenario sessions with idempotency and orphan recovery."""

    def __init__(
        self,
        store: SessionReceiptStore,
        executor_factory: Callable[[str], Any] | None = None,
        fleet: Any | None = None,
    ) -> None:
        self.store = store
        self.executor_factory = executor_factory or (lambda pid: None)
        self.fleet = fleet
        self._session_locks: dict[str, asyncio.Lock] = {}
        self._executors_by_run: dict[str, Any] = {}
        self._global_lock = asyncio.Lock()

    def _get_lock(self, lab_run_id: str) -> asyncio.Lock:
        if lab_run_id not in self._session_locks:
            self._session_locks[lab_run_id] = asyncio.Lock()
        return self._session_locks[lab_run_id]

    async def start(self, request: ExperimentStartRequest | dict[str, Any]) -> SessionReceipt:
        if isinstance(request, dict):
            request = ExperimentStartRequest.model_validate(request)

        lock = self._get_lock(request.lab_run_id)
        async with lock:
            # 1. Idempotency check: if run already exists, return existing receipt
            existing = await self.store.get(request.lab_run_id)
            if existing is not None:
                if (
                    existing.application_id != request.application_id
                    or existing.lab_run_id != request.lab_run_id
                ):
                    raise SessionLeaseConflict(
                        f"Conflict: existing session {request.lab_run_id} parameters differ"
                    )
                return existing

            # 2. Target fleet validation
            namespace = request.namespace or f"test-{request.application_id}"
            target_gen = request.target_generation or "gen-1"

            if self.fleet is not None:
                if hasattr(self.fleet, "is_ready") and not self.fleet.is_ready():
                    raise TargetNotReadyError("Fleet is not ready for experiments")
                if hasattr(self.fleet, "ready") and not self.fleet.ready:
                    raise TargetNotReadyError("Fleet is not ready for experiments")
                if hasattr(self.fleet, "get_status"):
                    status = self.fleet.get_status(request.application_id)
                    if status is not None:
                        state_str = getattr(status.state, "value", str(status.state))
                        if state_str != "READY":
                            raise TargetNotReadyError(
                                f"Application {request.application_id} is in state {state_str}"
                            )
                        target_gen = getattr(status, "generation", target_gen)

            if request.target_generation and request.target_generation != target_gen:
                raise TargetGenerationMismatchError(
                    f"Target generation mismatch: expected {request.target_generation} but got {target_gen}"
                )

            # 3. Acquire exclusive namespace lease
            receipt = await self.store.acquire(
                application_id=request.application_id,
                namespace=namespace,
                lab_run_id=request.lab_run_id,
                ttl_seconds=request.ttl_seconds,
                target_generation=target_gen,
            )

            # 4. Create problem executor and execute lifecycle steps
            executor = self.executor_factory(request.problem_id)
            if executor is None:
                receipt = await self.store.record_phase(
                    request.lab_run_id,
                    SessionPhase.FAULT_ACTIVE.value,
                    mutation_attempted=True,
                    mutation_confirmed=True,
                )
                return receipt
            self._executors_by_run[request.lab_run_id] = executor

            # Step 4a: Verify baseline
            receipt = await self.store.record_phase(
                request.lab_run_id,
                SessionPhase.VERIFYING_BASELINE.value,
            )
            executor.verify_baseline(expected_generation=target_gen)

            # Step 4b: Start run-owned workload
            receipt = await self.store.record_phase(
                request.lab_run_id,
                SessionPhase.STARTING_EXPERIMENT_WORKLOAD.value,
            )
            workload_receipt = executor.start_workload(request.lab_run_id)

            # Step 4c: Inject fault
            receipt = await self.store.record_phase(
                request.lab_run_id,
                SessionPhase.INJECTING_FAULT.value,
                mutation_attempted=True,
                workload_name=workload_receipt.name,
            )

            try:
                executor.inject_fault(request.lab_run_id)
            except Exception as exc:
                logger.error(f"Fault injection failed for {request.lab_run_id}: {exc}")
                receipt = await self.store.record_phase(
                    request.lab_run_id,
                    SessionPhase.RECOVERING.value,
                    mutation_attempted=True,
                    mutation_confirmed=False,
                    recovery_status="PENDING",
                    failure_code="FAULT_INJECTION_FAILED",
                )
                # Attempt recovery
                try:
                    executor.recover(request.lab_run_id)
                    await self.store.record_phase(
                        request.lab_run_id,
                        SessionPhase.FAILED.value,
                        recovery_status="SUCCEEDED",
                    )
                except Exception:
                    await self.store.record_phase(
                        request.lab_run_id,
                        SessionPhase.RECOVERY_FAILED.value,
                        recovery_status="FAILED",
                    )
                raise

            # Step 4d: Fault is now active and confirmed
            receipt = await self.store.record_phase(
                request.lab_run_id,
                SessionPhase.FAULT_ACTIVE.value,
                mutation_attempted=True,
                mutation_confirmed=True,
            )
            return receipt

    async def get(self, lab_run_id: str) -> SessionReceipt | None:
        return await self.store.get(lab_run_id)

    async def cancel(self, lab_run_id: str) -> SessionReceipt:
        lock = self._get_lock(lab_run_id)
        async with lock:
            receipt = await self.store.get(lab_run_id)
            if receipt is None:
                raise SessionNotFoundError(f"Session {lab_run_id} not found")

            if receipt.mutation_attempted:
                receipt = await self.store.record_phase(
                    lab_run_id,
                    SessionPhase.RECOVERING.value,
                    recovery_status="PENDING",
                )
                executor = self._executors_by_run.get(lab_run_id) or self.executor_factory(receipt.application_id)
                if executor is not None and hasattr(executor, "recover"):
                    try:
                        executor.recover(lab_run_id)
                    except Exception as exc:
                        logger.error(f"Recovery during cancel failed for {lab_run_id}: {exc}")
                        receipt = await self.store.record_phase(
                            lab_run_id,
                            SessionPhase.RECOVERY_FAILED.value,
                            recovery_status="FAILED",
                            failure_code="RECOVERY_FAILED",
                        )
                        return receipt

                receipt = await self.store.record_phase(
                    lab_run_id,
                    SessionPhase.CANCELLED.value,
                    recovery_status="SUCCEEDED",
                )
                await self.store.release(lab_run_id)
                self._executors_by_run.pop(lab_run_id, None)
                return receipt

            receipt = await self.store.record_phase(
                lab_run_id,
                SessionPhase.CANCELLED.value,
                recovery_status="NOT_REQUIRED",
            )
            await self.store.release(lab_run_id)
            return receipt

    async def recover(self, lab_run_id: str) -> SessionReceipt:
        lock = self._get_lock(lab_run_id)
        async with lock:
            receipt = await self.store.get(lab_run_id)
            if receipt is None:
                raise SessionNotFoundError(f"Session {lab_run_id} not found")

            receipt = await self.store.record_phase(
                lab_run_id,
                SessionPhase.RECOVERING.value,
                recovery_status="PENDING",
            )

            executor = self._executors_by_run.get(lab_run_id) or self.executor_factory(receipt.application_id)
            recovery_succeeded = True
            if executor is not None and hasattr(executor, "recover"):
                try:
                    res = executor.recover(lab_run_id)
                    recovery_succeeded = getattr(res, "succeeded", True)
                except Exception as exc:
                    logger.error(f"Recovery failed for {lab_run_id}: {exc}")
                    recovery_succeeded = False

            if recovery_succeeded:
                receipt = await self.store.record_phase(
                    lab_run_id,
                    SessionPhase.RECOVERED.value,
                    recovery_status="SUCCEEDED",
                )
                await self.store.release(lab_run_id)
                self._executors_by_run.pop(lab_run_id, None)
            else:
                receipt = await self.store.record_phase(
                    lab_run_id,
                    SessionPhase.RECOVERY_FAILED.value,
                    recovery_status="FAILED",
                    failure_code="RECOVERY_FAILED",
                )
                if self.fleet is not None and hasattr(self.fleet, "mark_degraded"):
                    self.fleet.mark_degraded(receipt.application_id, "RECOVERY_FAILED")

            return receipt

    async def reconcile_orphans(self, now: datetime | None = None) -> list[str]:
        """Find orphan sessions with expired leases and recover them sequentially."""
        orphans = await self.store.list_orphans(now)
        recovered_ids: list[str] = []

        for orphan in orphans:
            logger.warning(
                f"Reconciling orphan scenario session {orphan.lab_run_id} on {orphan.namespace}"
            )
            try:
                await self.recover(orphan.lab_run_id)
                recovered_ids.append(orphan.lab_run_id)
            except Exception as exc:
                logger.error(
                    f"Failed to reconcile orphan session {orphan.lab_run_id}: {exc}",
                    exc_info=True,
                )

        return recovered_ids
