"""Integration tests for Task 5: the LabRuntimeDriver-based demo worker path.

These exercise ``LabRunWorker`` constructed with an injected ``driver_registry``
(as opposed to the legacy ``runtime=`` FakeRuntime tests in
``test_lab_run_worker.py``, which continue to exercise the untouched legacy
``_advance`` path). The fake driver below satisfies the Task-4
``LabRuntimeDriver`` protocol directly.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import pytest
from tests.mongo_seed import flush
from k8s_incident_agent.platform_kernel.mongo import commit_unit

from k8s_incident_agent.alerts.domain import AlertRecord
from k8s_incident_agent.alerts.persistence import AlertRecordModel
from k8s_incident_agent.alerts.repository import AlertRepository
from k8s_incident_agent.alerts.schema import ALERTS_COLLECTION
from k8s_incident_agent.lab.domain import ObservationSnapshot, ObservedSample, RuntimeReceipt
from k8s_incident_agent.lab.models import LabRun, LabRunState, RecoveryStatus
from k8s_incident_agent.lab.repository import LabRunRepository
from k8s_incident_agent.lab.worker import LabRunWorker
from k8s_incident_agent.rca.domain import RcaRun, RcaState
from k8s_incident_agent.rca.repository import RcaRepository


class FakeIotDriver:
    """A minimal, fully-controllable ``LabRuntimeDriver`` test double."""

    def __init__(self) -> None:
        self.observe_normal = True
        self.renew_calls = 0
        self.release_calls = 0
        self.start_calls = 0
        self.recover_calls = 0

    async def check_readiness(self, scenario: Any):
        raise AssertionError("no catalog is configured; check_readiness should not be called")

    async def verify_baseline(self, run: LabRun) -> ObservationSnapshot:
        return ObservationSnapshot(
            captured_at=datetime.now(timezone.utc),
            samples=(
                ObservedSample(
                    key="device_up",
                    value=1.0 if self.observe_normal else 0.0,
                    source="prometheus:its-devices",
                    normal=self.observe_normal,
                ),
            ),
            complete=True,
            normal=self.observe_normal,
        )

    async def start(self, run: LabRun) -> RuntimeReceipt:
        self.start_calls += 1
        return RuntimeReceipt(
            run_id=run.id, generation="gen-1", phase="FAULT_ACTIVE",
            mutation_attempted=True, mutation_confirmed=True, recovery_confirmed=False,
            fault_started_at=datetime.now(timezone.utc),
        )

    async def status(self, run: LabRun) -> RuntimeReceipt:
        return RuntimeReceipt(
            run_id=run.id, generation="gen-1", phase="FAULT_ACTIVE",
            mutation_attempted=True, mutation_confirmed=True, recovery_confirmed=False,
        )

    async def recover(self, run: LabRun) -> RuntimeReceipt:
        self.recover_calls += 1
        return RuntimeReceipt(
            run_id=run.id, generation="gen-1", phase="RECOVERED",
            mutation_attempted=True, mutation_confirmed=True, recovery_confirmed=True,
            recovered_at=datetime.now(timezone.utc),
        )

    async def renew(self, run: LabRun) -> None:
        self.renew_calls += 1

    async def release(self, run: LabRun) -> None:
        self.release_calls += 1


class FakeFailingRcaIotDriver(FakeIotDriver):
    pass


def make_iot_run(**overrides: Any) -> LabRun:
    values = dict(
        suite_id="iot-demo", scenario_id="camera_stream_hang", application_id=None,
        problem_id="rtsp_hang", namespace=None, telemetry_source="its-devices",
        environment="development", execution_mode="telemetry", domain="iot",
        runtime_kind="its_simulator", target_kind="device", target_id="CAM-05",
        scope_key="its_simulator:global", hold_for_demo=True, demo_hold_seconds=60,
        expected_alert_names=["ItsCameraStreamHang"],
    )
    values.update(overrides)
    return LabRun.create(**values)


@pytest.fixture
async def factory(mongo_session_factory):
    session_factory = mongo_session_factory
    yield session_factory


async def _raise_camera_alert(factory, *, resolved: bool = False) -> str:
    async with factory() as session:
        alert = AlertRecord.raise_alert(
            fingerprint="camera-fp", alert_name="ItsCameraStreamHang",
            service="its-devices", environment="development", severity="critical",
            starts_at=datetime.now(timezone.utc),
            labels={"target_id": "CAM-05", "telemetry_source": "its-devices"},
        )
        if resolved:
            alert.apply_resolved(datetime.now(timezone.utc))
        await AlertRepository(session).save(alert)
        await flush(session)
        return alert.id


@pytest.mark.asyncio
async def test_demo_iot_run_drives_through_rca_hold_and_sample_verified_recovery(factory) -> None:
    driver = FakeIotDriver()
    run = make_iot_run()
    async with factory() as session:
        await LabRunRepository(session).create(run)
    worker = LabRunWorker(factory, driver_registry={"its_simulator": driver})

    # QUEUED -> ACQUIRING_LEASE -> VERIFYING_BASELINE
    await worker.process(run.id)
    async with factory() as session:
        current = await LabRunRepository(session).get(run.id)
    assert current.state is LabRunState.VERIFYING_BASELINE

    # VERIFYING_BASELINE -> start mutation -> OBSERVING
    await worker.process(run.id)
    async with factory() as session:
        current = await LabRunRepository(session).get(run.id)
    assert current.state is LabRunState.OBSERVING
    assert current.fault_injected is True
    assert current.baseline_observation is not None
    assert driver.start_calls == 1

    alert_id = await _raise_camera_alert(factory)

    # OBSERVING -> correlate alert -> ALERT_DETECTED
    await worker.process(run.id)
    async with factory() as session:
        current = await LabRunRepository(session).get(run.id)
    assert current.state is LabRunState.ALERT_DETECTED
    assert current.alert_id == alert_id
    assert alert_id in current.linked_alert_ids

    async with factory() as session:
        rca = RcaRun.create(alert_id=alert_id, analysis_version=1)
        await RcaRepository(session).save_run(rca)
        await flush(session)
        rca_id = rca.id

    # ALERT_DETECTED -> RCA_RUNNING (rca still QUEUED)
    await worker.process(run.id)
    async with factory() as session:
        current = await LabRunRepository(session).get(run.id)
    assert current.state is LabRunState.RCA_RUNNING
    assert current.rca_run_id == rca_id

    # RCA still running -> no transition yet
    await worker.process(run.id)
    async with factory() as session:
        current = await LabRunRepository(session).get(run.id)
    assert current.state is LabRunState.RCA_RUNNING

    async with factory() as session:
        rca = await RcaRepository(session).get_run_by_id(rca_id)
        rca.state = RcaState.COMPLETED
        await RcaRepository(session).save_run(rca)
        await flush(session)

    # RCA completed, hold_for_demo=True, no recovery requested yet -> hold
    await worker.process(run.id)
    async with factory() as session:
        current = await LabRunRepository(session).get(run.id)
    assert current.state is LabRunState.AWAITING_DEMO_RECOVERY
    assert driver.recover_calls == 0

    # Still holding until the operator requests recovery.
    await worker.process(run.id)
    async with factory() as session:
        current = await LabRunRepository(session).get(run.id)
    assert current.state is LabRunState.AWAITING_DEMO_RECOVERY

    async with factory() as session:
        held = await LabRunRepository(session).get(run.id, for_update=True)
        held.request_recovery()
        await LabRunRepository(session).save(held)

    # Operator requested recovery -> RECOVERING -> VERIFYING_RECOVERY
    await worker.process(run.id)
    async with factory() as session:
        current = await LabRunRepository(session).get(run.id)
    assert current.state is LabRunState.VERIFYING_RECOVERY
    assert current.recovery_status is RecoveryStatus.SUCCEEDED
    assert driver.recover_calls == 1

    # First fresh normal sample recorded, but the alert is still firing ->
    # recovery is not verified yet.
    await worker.process(run.id)
    async with factory() as session:
        current = await LabRunRepository(session).get(run.id)
    assert current.state is LabRunState.VERIFYING_RECOVERY
    assert len(current.recovery_observations) == 1

    async with factory() as session:
        alert = await AlertRepository(session).get_by_id(alert_id)
        alert.apply_resolved(datetime.now(timezone.utc))
        await AlertRepository(session).save(alert)
        await flush(session)

    # Second fresh normal sample plus the alert resolved -> COMPLETED.
    await worker.process(run.id)
    async with factory() as session:
        final = await LabRunRepository(session).get(run.id)
    assert final.state is LabRunState.COMPLETED
    assert final.recovery_status is RecoveryStatus.SUCCEEDED
    assert len(final.recovery_observations) == 2
    assert driver.release_calls == 1


@pytest.mark.asyncio
async def test_demo_run_records_rca_failure_and_still_recovers_but_stays_failed(factory) -> None:
    driver = FakeIotDriver()
    run = make_iot_run()
    async with factory() as session:
        await LabRunRepository(session).create(run)
    worker = LabRunWorker(factory, driver_registry={"its_simulator": driver})

    await worker.process(run.id)  # -> VERIFYING_BASELINE
    await worker.process(run.id)  # -> OBSERVING, fault injected
    alert_id = await _raise_camera_alert(factory)
    await worker.process(run.id)  # -> ALERT_DETECTED

    async with factory() as session:
        current = await LabRunRepository(session).get(run.id)
        rca = RcaRun.create(alert_id=current.alert_id, analysis_version=1)
        await RcaRepository(session).save_run(rca)
        await flush(session)
        rca_id = rca.id

    await worker.process(run.id)  # -> RCA_RUNNING

    async with factory() as session:
        rca = await RcaRepository(session).get_run_by_id(rca_id)
        rca.state = RcaState.FAILED
        await RcaRepository(session).save_run(rca)
        await flush(session)

    # RCA failed -> recorded as a failure AND recovery is still attempted
    # (the simulator fault is cleaned up even though analysis never
    # completed) -- but the run's terminal outcome stays FAILED, never
    # silently "succeeded" just because cleanup worked.
    await worker.process(run.id)
    async with factory() as session:
        final = await LabRunRepository(session).get(run.id)
    assert final.state is LabRunState.VERIFYING_RECOVERY
    assert driver.release_calls == 0
    async with factory() as session:
        alert = await AlertRepository(session).get_by_id(alert_id)
        alert.apply_resolved(datetime.now(timezone.utc))
        await AlertRepository(session).save(alert)
    await worker.process(run.id)
    await worker.process(run.id)
    async with factory() as session:
        final = await LabRunRepository(session).get(run.id)
    assert final.state is LabRunState.FAILED
    assert final.failure_code == "RCA_FAILED"
    assert final.recovery_status is RecoveryStatus.SUCCEEDED
    assert driver.recover_calls == 1
    assert driver.release_calls == 1


@pytest.mark.asyncio
async def test_demo_recovery_stays_insufficient_if_linked_alert_row_disappears(factory) -> None:
    driver = FakeIotDriver()
    run = make_iot_run(recovery_timeout_seconds=0)
    async with factory() as session:
        await LabRunRepository(session).create(run)
    worker = LabRunWorker(factory, driver_registry={"its_simulator": driver})

    await worker.process(run.id)  # -> VERIFYING_BASELINE
    await worker.process(run.id)  # -> OBSERVING

    alert_id = await _raise_camera_alert(factory)
    await worker.process(run.id)  # -> ALERT_DETECTED

    async with factory() as session:
        rca = RcaRun.create(alert_id=alert_id, analysis_version=1)
        rca.state = RcaState.COMPLETED
        await RcaRepository(session).save_run(rca)
        await flush(session)
        rca_id = rca.id

    await worker.process(run.id)  # -> RCA_RUNNING, picks up the completed RCA
    async with factory() as session:
        current = await LabRunRepository(session).get(run.id)
    assert current.rca_run_id == rca_id

    async with factory() as session:
        held = await LabRunRepository(session).get(run.id, for_update=True)
        held.request_recovery()
        await LabRunRepository(session).save(held)

    await worker.process(run.id)  # RCA_RUNNING -> RECOVERING -> VERIFYING_RECOVERY
    async with factory() as session:
        current = await LabRunRepository(session).get(run.id)
    assert current.state is LabRunState.VERIFYING_RECOVERY

    # Delete the linked alert row entirely: recovery must never be inferred
    # from its absence, so the run should time out on this phase (with
    # recovery_timeout_seconds=0 the phase deadline is immediate) rather than
    # ever reach COMPLETED.
    async with factory() as session:
        await session[ALERTS_COLLECTION].delete_one({"_id": alert_id})
        await flush(session)

    await worker.process(run.id)
    async with factory() as session:
        final = await LabRunRepository(session).get(run.id)
    assert final.state is not LabRunState.COMPLETED
