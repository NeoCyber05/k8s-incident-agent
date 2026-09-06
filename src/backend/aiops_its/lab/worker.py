"""Polling orchestrator for real-telemetry AIOpsLab runs."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any, Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aiops_its.alerts.domain import AlertStatus
from aiops_its.alerts.persistence import AlertRecordModel
from aiops_its.lab.models import LabRun, LabRunState, TERMINAL_STATES
from aiops_its.lab.repository import LabRunRepository
from aiops_its.lab.runtime_client import AIOpsLabRuntimeClient, AIOpsLabRuntimeError
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.database import get_session_factory
from aiops_its.platform_kernel.observability import get_logger
from aiops_its.rca.domain import RcaState
from aiops_its.rca.repository import RcaRepository


logger = get_logger("aiops_its.lab_worker")


class RuntimeClient(Protocol):
    async def start(self, problem_id: str) -> dict[str, Any]: ...
    async def get(self, run_id: str) -> dict[str, Any]: ...
    async def recover(self, run_id: str) -> dict[str, Any]: ...


class LabRunWorker:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession] | None = None,
        runtime: RuntimeClient | None = None,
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
                run.fail(exc.code)
            except Exception as exc:
                logger.exception(f"Lab run {run.id} failed at {run.state.value}: {exc}")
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

    async def _advance(self, session: AsyncSession, run: LabRun) -> None:
        if run.state is LabRunState.QUEUED:
            receipt = await self.runtime.start(run.problem_id)
            run.runtime_run_id = str(receipt["run_id"])
            run.transition_to(LabRunState.PREPARING_APPLICATION)
            return

        if run.state in {
            LabRunState.PREPARING_APPLICATION,
            LabRunState.VERIFYING_BASELINE,
            LabRunState.STARTING_WORKLOAD,
            LabRunState.INJECTING_FAULT,
        }:
            status = await self.runtime.get(self._runtime_id(run))
            runtime_state = status.get("state")
            if runtime_state == "FAILED":
                run.fault_injected = bool(status.get("fault_injected"))
                run.fail(str(status.get("failure_code") or "RUNTIME_FAILED"))
                return
            if runtime_state == "PREPARING":
                if run.state is LabRunState.PREPARING_APPLICATION:
                    run.transition_to(LabRunState.VERIFYING_BASELINE)
                return
            if runtime_state in {"BASELINE_READY", "WORKLOAD_RUNNING", "FAULT_ACTIVE"}:
                self._advance_to_observation(run, runtime_state)
            return

        if run.state is LabRunState.OBSERVING:
            alert = await self._find_matching_alert(session, run)
            if alert is not None:
                run.alert_id = alert.id
                run.transition_to(LabRunState.ALERT_DETECTED)
            elif self._phase_expired(run, run.alert_timeout_seconds):
                run.fail("ALERT_TIMEOUT", timed_out=True)
            return

        if run.state is LabRunState.ALERT_DETECTED:
            rca = await RcaRepository(session).get_latest_run_for_alert(run.alert_id or "")
            if rca is not None:
                run.rca_run_id = rca.id
                run.transition_to(LabRunState.RCA_RUNNING)
            return

        if run.state is LabRunState.RCA_RUNNING:
            rca = await RcaRepository(session).get_run_by_id(run.rca_run_id or "")
            if rca is None or rca.state not in {RcaState.COMPLETED, RcaState.FAILED}:
                return
            if rca.state is RcaState.FAILED:
                run.fail("RCA_FAILED")
                return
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

    def _advance_to_observation(self, run: LabRun, runtime_state: str) -> None:
        ordered = [
            LabRunState.VERIFYING_BASELINE,
            LabRunState.STARTING_WORKLOAD,
            LabRunState.INJECTING_FAULT,
        ]
        targets = {
            "BASELINE_READY": LabRunState.STARTING_WORKLOAD,
            "WORKLOAD_RUNNING": LabRunState.INJECTING_FAULT,
            "FAULT_ACTIVE": LabRunState.OBSERVING,
        }
        target = targets[runtime_state]
        for state in ordered:
            if run.state is state:
                break
            if state in {LabRunState.VERIFYING_BASELINE, LabRunState.STARTING_WORKLOAD}:
                run.transition_to(state)
        while run.state is not target:
            if run.state is LabRunState.PREPARING_APPLICATION:
                run.transition_to(LabRunState.VERIFYING_BASELINE)
            elif run.state is LabRunState.VERIFYING_BASELINE:
                run.transition_to(LabRunState.STARTING_WORKLOAD)
            elif run.state is LabRunState.STARTING_WORKLOAD:
                run.transition_to(LabRunState.INJECTING_FAULT)
            elif run.state is LabRunState.INJECTING_FAULT:
                run.fault_injected = True
                run.transition_to(LabRunState.OBSERVING)
            else:
                break

    async def _recover(self, run: LabRun) -> None:
        if run.runtime_run_id:
            result = await self.runtime.recover(run.runtime_run_id)
            if result.get("state") != "RECOVERED":
                run.complete_recovery(succeeded=False)
                run.failure_code = "RECOVERY_FAILED"
                return
        if run.pending_terminal_state is not None:
            run.complete_recovery(succeeded=True)
        else:
            from aiops_its.lab.models import RecoveryStatus
            run.recovery_status = RecoveryStatus.SUCCEEDED
            run.transition_to(LabRunState.VERIFYING_RECOVERY)

    async def _find_matching_alert(self, session: AsyncSession, run: LabRun):
        models = (
            await session.execute(
                select(AlertRecordModel)
                .where(
                    AlertRecordModel.environment == run.environment,
                    AlertRecordModel.status == AlertStatus.FIRING.value,
                    AlertRecordModel.received_at >= run.created_at,
                )
                .order_by(AlertRecordModel.received_at)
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
