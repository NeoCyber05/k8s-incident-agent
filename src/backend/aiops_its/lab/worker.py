"""Polling orchestrator for real-telemetry AIOpsLab runs."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aiops_its.alerts.domain import AlertStatus
from aiops_its.alerts.persistence import AlertRecordModel
from aiops_its.lab.models import LabRun, LabRunState, RecoveryStatus, TERMINAL_STATES
from aiops_its.lab.repository import LabRunRepository
from aiops_its.lab.runtime_client import AIOpsLabRuntimeClient, AIOpsLabRuntimeError
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.database import get_session_factory
from aiops_its.platform_kernel.observability import get_logger
from aiops_its.rca.domain import RcaState
from aiops_its.rca.repository import RcaRepository

logger = get_logger("aiops_its.lab_worker")


class LabRunWorker:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession] | None = None,
        runtime: Any | None = None,
    ) -> None:
        self.session_factory = session_factory or get_session_factory()
        self.runtime = runtime or AIOpsLabRuntimeClient(settings.AIOPSLAB_RUNTIME_URL)

    async def process_next(self) -> LabRun | None:
        async with self.session_factory() as session:
            run = await LabRunRepository(session).claim_next()
        if run is None:
            return None
        return await self.process(run.id)

    async def process(self, run_id: str) -> LabRun | None:
        async with self.session_factory() as session:
            repository = LabRunRepository(session)
            run = await repository.get(run_id, for_update=True)
            if run is None or run.state in TERMINAL_STATES:
                return run
            try:
                await self._advance(session, run)
            except AIOpsLabRuntimeError as exc:
                logger.warning(f"Lab run {run.id} could not reach runtime: {exc.code}")
                if run.state is LabRunState.RECOVERING:
                    run.failure_code = exc.code
                    run.pending_terminal_state = LabRunState.FAILED
                    run.complete_recovery(succeeded=False)
                    await repository.save(run)
                    return run
                if (
                    run.state in {
                        LabRunState.INJECTING_FAULT,
                        LabRunState.OBSERVING,
                        LabRunState.ALERT_DETECTED,
                        LabRunState.RCA_RUNNING,
                    }
                    or run.fault_injected
                    or run.mutation_attempted
                ):
                    run.mutation_attempted = True
                    run.fail(exc.code, timed_out=True)
                else:
                    run.fail(exc.code)
            except Exception as exc:
                logger.exception(f"Lab run {run.id} failed at {run.state.value}: {exc}")
                if run.state is LabRunState.RECOVERING:
                    run.failure_code = f"LAB_{type(exc).__name__.upper()}"
                    run.pending_terminal_state = LabRunState.FAILED
                    run.complete_recovery(succeeded=False)
                    await repository.save(run)
                    return run
                if (
                    run.state in {
                        LabRunState.INJECTING_FAULT,
                        LabRunState.OBSERVING,
                        LabRunState.ALERT_DETECTED,
                        LabRunState.RCA_RUNNING,
                    }
                    or run.fault_injected
                    or run.mutation_attempted
                ):
                    run.mutation_attempted = True
                    run.fail(f"LAB_{type(exc).__name__.upper()}", timed_out=True)
                else:
                    run.fail(f"LAB_{type(exc).__name__.upper()}")
            await repository.save(run)
            return run

    async def fail_run(
        self, run_id: str, code: str, *, timed_out: bool = False, cancelled: bool = False
    ) -> LabRun | None:
        async with self.session_factory() as session:
            repository = LabRunRepository(session)
            run = await repository.get(run_id, for_update=True)
            if run is None:
                return None
            run.fail(code, timed_out=timed_out, cancelled=cancelled)
            await repository.save(run)
            return run

    async def _is_target_ready(self, run: LabRun) -> bool:
        if hasattr(self.runtime, "target_state"):
            return getattr(self.runtime, "target_state") == "READY"
        if hasattr(self.runtime, "get_target_status"):
            try:
                status = await self.runtime.get_target_status(run.application_id)
                return status.get("state") == "READY"
            except Exception:
                return True
        return True

    async def _advance(self, session: AsyncSession, run: LabRun) -> None:
        if run.state is LabRunState.QUEUED:
            if not await self._is_target_ready(run):
                run.transition_to(LabRunState.WAITING_FOR_TARGET)
                return
            run.transition_to(LabRunState.ACQUIRING_LEASE)
            await self._start_session(run)
            return

        if run.state is LabRunState.WAITING_FOR_TARGET:
            if not await self._is_target_ready(run):
                return
            run.transition_to(LabRunState.ACQUIRING_LEASE)
            await self._start_session(run)
            return

        if run.state is LabRunState.ACQUIRING_LEASE:
            await self._start_session(run)
            return

        if run.state in {
            LabRunState.PREPARING_APPLICATION,
            LabRunState.VERIFYING_BASELINE,
            LabRunState.STARTING_EXPERIMENT_WORKLOAD,
            LabRunState.STARTING_WORKLOAD,
            LabRunState.INJECTING_FAULT,
        }:
            status = getattr(self.runtime, "receipt", None)
            if status is None:
                if hasattr(self.runtime, "get_experiment"):
                    status = await self.runtime.get_experiment(run.id)
                else:
                    status = await self.runtime.get(self._runtime_id(run))

            if status.get("mutation_attempted"):
                run.mutation_attempted = True

            runtime_state = status.get("phase") or status.get("state")
            if runtime_state in {"FAILED", "RECOVERY_FAILED"}:
                run.fault_injected = bool(status.get("fault_injected") or status.get("mutation_attempted"))
                run.fail(str(status.get("failure_code") or "RUNTIME_FAILED"))
                return
            if runtime_state == "PREPARING":
                if run.state is LabRunState.PREPARING_APPLICATION:
                    run.transition_to(LabRunState.VERIFYING_BASELINE)
                return
            if runtime_state in {"BASELINE_READY", "WORKLOAD_RUNNING", "FAULT_ACTIVE"}:
                self._advance_to_observation(run, runtime_state)
                return
            if runtime_state == "INJECTING_FAULT" and status.get("mutation_attempted"):
                run.mutation_attempted = True
                run.fail("RUNTIME_TIMEOUT", timed_out=True)
                return
            return

        if run.state is LabRunState.OBSERVING:
            # Heartbeat lease renewal
            if hasattr(self.runtime, "renew_lease"):
                try:
                    await self.runtime.renew_lease(run.id)
                except Exception:
                    pass

            alert = await self._find_matching_alert(session, run)
            if alert is not None:
                run.alert_id = alert.id
                run.transition_to(LabRunState.ALERT_DETECTED)
            elif self._phase_expired(run, run.alert_timeout_seconds):
                run.fail("ALERT_TIMEOUT", timed_out=True)
            return

        if run.state is LabRunState.ALERT_DETECTED:
            if run.manual_investigation:
                run.transition_to(LabRunState.AWAITING_MANUAL_RECOVERY)
                return
            rca = await RcaRepository(session).get_latest_run_for_alert(run.alert_id or "")
            if rca is not None:
                run.rca_run_id = rca.id
                run.transition_to(LabRunState.RCA_RUNNING)
            return

        if run.state is LabRunState.RCA_RUNNING:
            if hasattr(self.runtime, "renew_lease"):
                try:
                    await self.runtime.renew_lease(run.id)
                except Exception:
                    pass

            rca = await RcaRepository(session).get_run_by_id(run.rca_run_id or "")
            if rca is None or rca.state not in {RcaState.COMPLETED, RcaState.FAILED, RcaState.INSUFFICIENT_DATA}:
                return
            if rca.state in {RcaState.FAILED, RcaState.INSUFFICIENT_DATA}:
                run.fail("RCA_INSUFFICIENT_DATA" if rca.state is RcaState.INSUFFICIENT_DATA else "RCA_FAILED")
                return
            run.transition_to(LabRunState.RECOVERING)
            await self._recover(run)
            return

        if run.state is LabRunState.AWAITING_MANUAL_RECOVERY:
            if run.recovery_requested or self._phase_expired(run, run.manual_hold_seconds):
                run.transition_to(LabRunState.RECOVERING)
                await self._recover(run)
            return

        if run.state is LabRunState.RECOVERING:
            await self._recover(run)
            return

        if run.state is LabRunState.VERIFYING_RECOVERY:
            alert = await session.get(AlertRecordModel, run.alert_id) if run.alert_id else None
            if alert is None or alert.status == AlertStatus.RESOLVED.value:
                run.transition_to(LabRunState.COMPLETED)
            elif self._phase_expired(run, run.recovery_timeout_seconds):
                run.fail("RECOVERY_ALERT_TIMEOUT", timed_out=True)

    async def _start_session(self, run: LabRun) -> None:
        receipt = getattr(self.runtime, "receipt", None)
        if receipt is None:
            if hasattr(self.runtime, "start_experiment"):
                receipt = await self.runtime.start_experiment({
                    "lab_run_id": run.id,
                    "application_id": run.application_id,
                    "problem_id": run.problem_id,
                    "namespace": run.namespace,
                    "target_generation": run.target_generation,
                    "ttl_seconds": max(
                        900,
                        run.baseline_timeout_seconds + run.alert_timeout_seconds + run.recovery_timeout_seconds
                        + (run.manual_hold_seconds if run.manual_investigation else 0),
                    ),
                })
            else:
                receipt = await self.runtime.start(run.problem_id)

        run.runtime_run_id = str(receipt.get("run_id") or receipt.get("lab_run_id") or run.id)
        run.runtime_session_id = receipt.get("receipt_name") or receipt.get("runtime_session_id")
        run.lease_name = receipt.get("lease_name")
        run.mutation_receipt_name = receipt.get("receipt_name") or receipt.get("mutation_receipt_name")
        run.target_generation = receipt.get("target_generation") or run.target_generation
        if receipt.get("mutation_attempted"):
            run.mutation_attempted = True
        if receipt.get("mutation_confirmed"):
            run.fault_injected = True

        run.transition_to(LabRunState.VERIFYING_BASELINE)
        phase = receipt.get("phase") or receipt.get("state")
        if phase in {"BASELINE_READY", "WORKLOAD_RUNNING", "FAULT_ACTIVE"}:
            self._advance_to_observation(run, phase)

    def _advance_to_observation(self, run: LabRun, runtime_state: str) -> None:
        targets = {
            "BASELINE_READY": LabRunState.STARTING_EXPERIMENT_WORKLOAD,
            "WORKLOAD_RUNNING": LabRunState.INJECTING_FAULT,
            "FAULT_ACTIVE": LabRunState.OBSERVING,
        }
        target = targets.get(runtime_state, LabRunState.OBSERVING)
        while run.state != target:
            if run.state is LabRunState.PREPARING_APPLICATION:
                run.transition_to(LabRunState.VERIFYING_BASELINE)
            elif run.state is LabRunState.VERIFYING_BASELINE:
                run.transition_to(LabRunState.STARTING_EXPERIMENT_WORKLOAD)
            elif run.state in {LabRunState.STARTING_WORKLOAD, LabRunState.STARTING_EXPERIMENT_WORKLOAD}:
                run.transition_to(LabRunState.INJECTING_FAULT)
            elif run.state is LabRunState.INJECTING_FAULT:
                run.mutation_attempted = True
                run.fault_injected = True
                run.transition_to(LabRunState.OBSERVING)
            else:
                break

    async def _recover(self, run: LabRun) -> None:
        if hasattr(self.runtime, "recover_experiment"):
            result = await self.runtime.recover_experiment(run.id)
        elif run.runtime_run_id:
            result = await self.runtime.recover(run.runtime_run_id)
        else:
            result = {}

        phase = result.get("phase") or result.get("state")
        if phase != "RECOVERED":
            run.complete_recovery(succeeded=False)
            run.failure_code = "RECOVERY_FAILED"
            return

        if run.pending_terminal_state is not None:
            run.complete_recovery(succeeded=True)
        else:
            run.recovery_status = RecoveryStatus.SUCCEEDED
            run.transition_to(LabRunState.VERIFYING_RECOVERY)

    async def _find_matching_alert(self, session: AsyncSession, run: LabRun):
        models = (
            await session.execute(
                select(AlertRecordModel)
                .where(
                    AlertRecordModel.environment == run.environment,
                    AlertRecordModel.status == AlertStatus.FIRING.value,
                    AlertRecordModel.last_seen_at >= run.created_at,
                )
                .order_by(AlertRecordModel.last_seen_at)
            )
        ).scalars()
        for model in models:
            labels = model.labels or {}
            if labels.get("application") != run.application_id:
                continue
            if labels.get("namespace") != run.namespace:
                continue
            source = labels.get("telemetry_source", run.telemetry_source)
            if source == run.telemetry_source:
                return model
        return None

    @staticmethod
    def _runtime_id(run: LabRun) -> str:
        if not run.runtime_run_id:
            raise AIOpsLabRuntimeError("runtime run ID is missing")
        return run.runtime_run_id

    @staticmethod
    def _phase_expired(run: LabRun, timeout_seconds: int) -> bool:
        last = datetime.fromisoformat(run.transitions[-1]["at"])
        return (datetime.now(timezone.utc) - last).total_seconds() >= timeout_seconds

    async def run_loop(self, poll_interval_seconds: float = 1.0) -> None:
        logger.info("Starting AIOpsLab run worker polling loop")
        while True:
            try:
                if await self.process_next() is None:
                    await asyncio.sleep(poll_interval_seconds)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception(f"AIOpsLab worker polling pass failed: {exc}")
                await asyncio.sleep(poll_interval_seconds)


async def main() -> None:
    await LabRunWorker().run_loop()


if __name__ == "__main__":
    asyncio.run(main())
