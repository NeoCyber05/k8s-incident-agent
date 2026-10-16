"""Stopping must restore telemetry and release ownership, even after a failed run."""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI

from aiops_its.lab.api import lab_router
from aiops_its.lab.domain import ObservationSnapshot, ObservedSample, RuntimeReceipt
from aiops_its.lab.iot_runtime_client import IotRuntimeClient, IotRuntimeError
from aiops_its.lab.models import LabRun, LabRunState, RecoveryStatus
from aiops_its.lab.repository import LabRunRepository
from aiops_its.lab.worker import LabRunWorker


def make_run(**values):
    return LabRun.create(
        suite_id="iot-demo", scenario_id="camera_stream_hang", problem_id="rtsp_hang",
        domain="iot", runtime_kind="its_simulator", telemetry_source="its-devices",
        environment="development", execution_mode="telemetry", target_kind="device",
        target_id="CAM-05", **values,
    )


def receipt(run, *, phase="recovered"):
    return RuntimeReceipt(
        run_id=run.id, generation="30-1", phase=phase, mutation_attempted=True,
        mutation_confirmed=True, recovery_confirmed=phase == "recovered",
    )


@pytest.fixture
async def client(mongo_db, monkeypatch):
    app = FastAPI()
    app.state.mongo_db = mongo_db
    app.include_router(lab_router)
    monkeypatch.setattr(IotRuntimeClient, "owner", AsyncMock(return_value=None), raising=False)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        yield client


@pytest.mark.asyncio
@pytest.mark.parametrize("stored_generation", ["30-1", None])
async def test_failed_owner_is_visible_and_can_be_stopped(client, mongo_db, monkeypatch, stored_generation):
    run = make_run(state=LabRunState.FAILED, failure_code="RCA_FAILED", fault_injected=True,
                   runtime_session_id=stored_generation, recovery_status=RecoveryStatus.SUCCEEDED)
    await LabRunRepository(mongo_db).create(run)
    monkeypatch.setattr(IotRuntimeClient, "owner", AsyncMock(return_value=receipt(run)), raising=False)

    listed = (await client.get("/api/v1/lab/runs?active=true&domain=iot")).json()["items"]
    assert [item["run_id"] for item in listed] == [run.id]
    assert listed[0]["cleanup_required"] is True
    assert (await client.get(f"/api/v1/lab/runs/{run.id}")).json()["cleanup_required"] is True

    stopped = await client.post(f"/api/v1/lab/runs/{run.id}/cancel")
    assert stopped.status_code == 202
    current = await LabRunRepository(mongo_db).get(run.id)
    assert current.state is LabRunState.RECOVERING
    assert current.pending_terminal_state is LabRunState.FAILED
    assert current.failure_code == "RCA_FAILED"
    assert current.runtime_session_id == "30-1"
    assert current.recovery_observations == []


@pytest.mark.asyncio
async def test_stopping_released_terminal_run_is_a_noop(client, mongo_db):
    run = make_run(state=LabRunState.FAILED, runtime_session_id="30-1")
    await LabRunRepository(mongo_db).create(run)
    response = await client.post(f"/api/v1/lab/runs/{run.id}/cancel")
    assert response.status_code == 202
    assert response.json()["state"] == "FAILED"


@pytest.mark.asyncio
async def test_cancel_during_start_is_reconciled_after_mutation(client, mongo_db):
    run = make_run(state=LabRunState.STARTING_EXPERIMENT_WORKLOAD)
    await LabRunRepository(mongo_db).create(run)

    async def start(_run):
        response = await client.post(f"/api/v1/lab/runs/{run.id}/cancel")
        assert response.status_code == 202
        return receipt(run, phase="active")

    driver = SimpleNamespace(start=start)
    worker = LabRunWorker(db=mongo_db, driver_registry={"its_simulator": driver})
    await worker.process(run.id)
    current = await LabRunRepository(mongo_db).get(run.id)
    assert current.state is LabRunState.RECOVERING
    assert current.runtime_session_id == "30-1"
    assert current.pending_terminal_state is LabRunState.CANCELLED


@pytest.mark.asyncio
async def test_stop_racing_receipt_save_cannot_lose_the_generation(client, mongo_db, monkeypatch):
    run = make_run(state=LabRunState.STARTING_EXPERIMENT_WORKLOAD)
    await LabRunRepository(mongo_db).create(run)
    save = LabRunRepository.save_if_revision
    raced = False

    async def racing_save(repository, current, revision):
        nonlocal raced
        if current.runtime_session_id and not raced:
            raced = True
            await client.post(f"/api/v1/lab/runs/{run.id}/cancel")
        return await save(repository, current, revision)

    monkeypatch.setattr(LabRunRepository, "save_if_revision", racing_save)
    driver = SimpleNamespace(start=AsyncMock(return_value=receipt(run, phase="active")))
    await LabRunWorker(db=mongo_db, driver_registry={"its_simulator": driver}).process(run.id)
    current = await LabRunRepository(mongo_db).get(run.id)
    assert raced
    assert current.runtime_session_id == "30-1"
    assert current.mutation_attempted
    assert current.pending_terminal_state is LabRunState.CANCELLED
    assert current.state is LabRunState.RECOVERING


@pytest.mark.asyncio
async def test_simulator_outage_does_not_hide_cloud_runs(client, mongo_db, monkeypatch):
    from aiops_its.lab.iot_runtime_client import IotRuntimeError

    run = make_run()
    run.domain, run.runtime_kind = "cloud", "aiopslab"
    run.application_id, run.namespace, run.scope_key = "hotel", "hotel", "cloud:hotel"
    await LabRunRepository(mongo_db).create(run)
    monkeypatch.setattr(IotRuntimeClient, "owner", AsyncMock(side_effect=IotRuntimeError("offline")))
    response = await client.get("/api/v1/lab/runs?active=true")
    assert response.status_code == 200
    assert response.json()["items"][0]["run_id"] == run.id
    assert response.json()["simulator_error"]


@pytest.mark.asyncio
async def test_stop_waits_for_uncorrelated_fault_alert_to_resolve(mongo_db):
    from aiops_its.alerts.domain import AlertRecord
    from aiops_its.alerts.repository import AlertRepository

    run = make_run(state=LabRunState.VERIFYING_RECOVERY, fault_injected=True,
                   runtime_session_id="30-1", recovery_status=RecoveryStatus.SUCCEEDED,
                   recovery_started_at=datetime.now(timezone.utc))
    await LabRunRepository(mongo_db).create(run)
    alert = AlertRecord.raise_alert(fingerprint="stop-alert", alert_name="ITSCameraOffline", service="its-collector",
        environment="development", severity="critical", starts_at=datetime.now(timezone.utc),
        labels={"device_id": "CAM-05", "telemetry_source": "its-devices"})
    await AlertRepository(mongo_db).save(alert)

    async def observe(_run):
        return ObservationSnapshot(captured_at=datetime.now(timezone.utc), samples=(), complete=True, normal=True)

    driver = SimpleNamespace(verify_baseline=observe, release=AsyncMock())
    worker = LabRunWorker(db=mongo_db, driver_registry={"its_simulator": driver})
    await worker.process(run.id)
    await worker.process(run.id)
    driver.release.assert_not_awaited()
    assert alert.id in (await LabRunRepository(mongo_db).get(run.id)).linked_alert_ids
    alert.apply_resolved(datetime.now(timezone.utc))
    await AlertRepository(mongo_db).save(alert)
    await worker.process(run.id)
    driver.release.assert_awaited_once()


@pytest.mark.asyncio
async def test_stop_before_injection_does_not_create_a_fault(client, mongo_db):
    run = make_run(state=LabRunState.STARTING_EXPERIMENT_WORKLOAD)
    await LabRunRepository(mongo_db).create(run)
    await client.post(f"/api/v1/lab/runs/{run.id}/cancel")
    driver = SimpleNamespace(start=AsyncMock(), status=AsyncMock(
        side_effect=IotRuntimeError("no session", code="IOT_RUNTIME_NOT_FOUND")))
    worker = LabRunWorker(db=mongo_db, driver_registry={"its_simulator": driver})
    await worker.process(run.id)
    driver.start.assert_not_awaited()
    assert (await LabRunRepository(mongo_db).get(run.id)).state is LabRunState.CANCELLED


@pytest.mark.asyncio
async def test_stop_recovers_receipt_from_worker_that_crashed_after_start(client, mongo_db):
    run = make_run(state=LabRunState.STARTING_EXPERIMENT_WORKLOAD, recovery_requested=True)
    await LabRunRepository(mongo_db).create(run)
    driver = SimpleNamespace(start=AsyncMock(), status=AsyncMock(return_value=receipt(run, phase="active")))
    await LabRunWorker(db=mongo_db, driver_registry={"its_simulator": driver}).process(run.id)
    current = await LabRunRepository(mongo_db).get(run.id)
    driver.start.assert_not_awaited()
    assert current.state is LabRunState.RECOVERING
    assert current.runtime_session_id == "30-1"


@pytest.mark.asyncio
async def test_cancel_during_baseline_cannot_inject_a_fault(client, mongo_db):
    run = make_run(state=LabRunState.VERIFYING_BASELINE)
    await LabRunRepository(mongo_db).create(run)

    async def observe(_run):
        await client.post(f"/api/v1/lab/runs/{run.id}/cancel")
        return ObservationSnapshot(captured_at=datetime.now(timezone.utc), samples=(), complete=True, normal=True)

    driver = SimpleNamespace(verify_baseline=observe, start=AsyncMock())
    worker = LabRunWorker(db=mongo_db, driver_registry={"its_simulator": driver})
    await worker.process(run.id)
    driver.start.assert_not_awaited()
    assert (await LabRunRepository(mongo_db).get(run.id)).state is LabRunState.CANCELLED


@pytest.mark.asyncio
async def test_observation_does_not_overwrite_stop_intent(mongo_db):
    run = make_run(state=LabRunState.OBSERVING, mutation_attempted=True)
    repository = LabRunRepository(mongo_db)
    await repository.create(run)
    run.fail("CANCELLED_BY_USER", cancelled=True)
    await repository.save_if_revision(run, run.revision)
    snapshot = ObservationSnapshot(captured_at=datetime.now(timezone.utc), samples=(), complete=True, normal=True)
    await repository.record_observation(run.id, snapshot, [])
    current = await repository.get(run.id)
    assert current.state is LabRunState.RECOVERING
    assert current.pending_terminal_state is LabRunState.CANCELLED
    assert current.revision == run.revision


@pytest.mark.asyncio
@pytest.mark.parametrize("terminal", [LabRunState.FAILED, LabRunState.CANCELLED, LabRunState.TIMED_OUT])
async def test_failure_cleanup_verifies_samples_then_releases_before_terminalizing(mongo_db, terminal):
    run = make_run(state=LabRunState.RECOVERING, fault_injected=True, mutation_attempted=True,
                   runtime_session_id="30-1", pending_terminal_state=terminal, failure_code="original")
    await LabRunRepository(mongo_db).create(run)

    async def observe(_run):
        now = datetime.now(timezone.utc)
        return ObservationSnapshot(captured_at=now, samples=(ObservedSample(
            key="device_up", value=1.0, source="prometheus:its-devices", normal=True,
            observed_at=now),), complete=True, normal=True)

    driver = SimpleNamespace(recover=AsyncMock(return_value=receipt(run)),
                             verify_baseline=observe, release=AsyncMock())
    worker = LabRunWorker(db=mongo_db, driver_registry={"its_simulator": driver})
    await worker.process(run.id)
    assert (await LabRunRepository(mongo_db).get(run.id)).state is LabRunState.VERIFYING_RECOVERY
    await worker.process(run.id)
    driver.release.assert_not_awaited()
    await worker.process(run.id)
    driver.release.assert_awaited_once()
    current = await LabRunRepository(mongo_db).get(run.id)
    assert current.state is terminal
    assert current.failure_code == "original"
    assert current.recovery_status is RecoveryStatus.SUCCEEDED


@pytest.mark.asyncio
async def test_release_failure_keeps_run_retryable_and_not_completed(mongo_db):
    run = make_run(state=LabRunState.VERIFYING_RECOVERY, fault_injected=True,
                   runtime_session_id="30-1", recovery_status=RecoveryStatus.SUCCEEDED,
                   recovery_started_at=datetime.now(timezone.utc))
    await LabRunRepository(mongo_db).create(run)

    async def observe(_run):
        now = datetime.now(timezone.utc)
        return ObservationSnapshot(captured_at=now, samples=(), complete=True, normal=True)

    driver = SimpleNamespace(verify_baseline=observe, release=AsyncMock(side_effect=RuntimeError("offline")))
    worker = LabRunWorker(db=mongo_db, driver_registry={"its_simulator": driver})
    await worker.process(run.id)
    await worker.process(run.id)
    current = await LabRunRepository(mongo_db).get(run.id)
    assert current.state is LabRunState.VERIFYING_RECOVERY
    driver.release.side_effect = None
    await worker.process(run.id)
    assert (await LabRunRepository(mongo_db).get(run.id)).state is LabRunState.COMPLETED


@pytest.mark.asyncio
async def test_owner_client_uses_authenticated_read_only_route():
    def handler(request):
        assert request.method == "GET"
        assert request.url.path == "/session-owner"
        assert request.headers["X-Simulator-Token"] == "test-token"
        return httpx.Response(200, content="null", headers={"Content-Type": "application/json"})

    client = IotRuntimeClient("http://simulator", "test-token", transport=httpx.MockTransport(handler))
    assert await client.owner() is None
