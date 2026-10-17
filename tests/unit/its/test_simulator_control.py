from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from aiops_its.its.collector.events import EventEmitter
from aiops_its.its.collector.exporter import FieldMetricsCollector
from aiops_its.its.simulator.app import SimulatorRuntime, create_simulator_app
from aiops_its.its.simulator.control import SimulatorControl, SimulatorControlError
from aiops_its.its.simulator.control_store import ControlStore
from aiops_its.its.simulator.engine import FieldSimulator
from aiops_its.its.simulator.scenarios import ScenarioRunner, default_scenarios_path, load_scenarios
from aiops_its.its.topology import default_topology_path, load_topology
from tests.unit.its.hybrid_doc import hybrid_topology


@pytest.fixture
def topology():
    return load_topology(default_topology_path())


def _build_control(topology, tmp_path, *, suffix="a", validation_topology=None):
    simulator = FieldSimulator(topology, seed=1)
    runner = ScenarioRunner(simulator, load_scenarios(default_scenarios_path()))
    metrics = FieldMetricsCollector(topology, "simulator")
    runtime = SimulatorRuntime(simulator, runner, metrics, emitter=EventEmitter(sink=lambda _line: None))
    store = ControlStore(tmp_path / f"control-{suffix}.sqlite3")
    control = SimulatorControl(store, runtime, topology=validation_topology)
    return control, store, runtime


@pytest.fixture
def control(topology, tmp_path):
    control, _store, _runtime = _build_control(topology, tmp_path)
    return control


async def test_schedule_done_keeps_fault_owner(control):
    first = await control.start("run-a", "rtsp_hang", None, 900)
    second = await control.start("run-a", "rtsp_hang", None, 900)
    assert second.run_id == first.run_id
    assert (await control.status("run-a")).mutation_confirmed
    assert control.owner_run_id == "run-a"


async def test_second_run_conflict_raises_simulator_busy(control):
    await control.start("run-a", "camera_fail", None, 900)
    with pytest.raises(SimulatorControlError) as exc_info:
        await control.start("run-b", "camera_fail", None, 900)
    assert exc_info.value.code == "SIMULATOR_BUSY"


async def test_owner_route_reports_recovered_owner_until_release(control):
    app = create_simulator_app(control.runtime, control=control, token="test-token", run_loop=False)
    with TestClient(app) as client:
        assert client.get("/session-owner").status_code == 401
        headers = {"X-Simulator-Token": "test-token"}
        assert client.get("/session-owner", headers=headers).json() is None
        started = client.post("/sessions/owner-run/start", headers=headers,
                              json={"scenario_name": "rtsp_hang"}).json()
        generation = {"generation": started["generation"]}
        client.post("/sessions/owner-run/recover", headers=headers, json=generation)
        owner = client.get("/session-owner", headers=headers).json()
        assert owner["run_id"] == "owner-run"
        assert owner["phase"] == "recovered"
        assert client.post("/sessions/owner-run/release", headers=headers, json=generation).status_code == 204
        assert client.get("/session-owner", headers=headers).json() is None


async def test_unknown_scenario_is_rejected(control):
    with pytest.raises(SimulatorControlError) as exc_info:
        await control.start("run-a", "does_not_exist", None, 900)
    assert exc_info.value.code == "SIMULATOR_UNKNOWN_SCENARIO"
    assert control.owner_run_id is None


async def test_unknown_target_is_rejected(control):
    with pytest.raises(SimulatorControlError) as exc_info:
        await control.start("run-a", "camera_fail", "NOT-A-NODE", 900)
    assert exc_info.value.code == "SIMULATOR_UNKNOWN_TARGET"
    assert control.owner_run_id is None


async def test_hardware_source_target_is_rejected(topology, tmp_path):
    hybrid = hybrid_topology()
    control, _store, _runtime = _build_control(topology, tmp_path, suffix="hw", validation_topology=hybrid)
    with pytest.raises(SimulatorControlError) as exc_info:
        await control.start("run-a", "camera_fail", "CAM-LAB-02", 900)
    assert exc_info.value.code == "SIMULATOR_TARGET_UNAVAILABLE"
    assert control.owner_run_id is None


async def test_recover_keeps_owner_until_explicit_release(control):
    receipt = await control.start("run-a", "camera_fail", None, 900)
    recovered = await control.recover("run-a", receipt.generation)
    assert recovered.recovery_confirmed is True
    assert recovered.phase == "recovered"
    assert control.owner_run_id == "run-a"  # ownership survives recovery
    await control.release("run-a", receipt.generation)
    assert control.owner_run_id is None


async def test_release_before_recovery_is_rejected(control):
    receipt = await control.start("run-a", "camera_fail", None, 900)
    with pytest.raises(SimulatorControlError) as exc_info:
        await control.release("run-a", receipt.generation)
    assert exc_info.value.code == "SIMULATOR_NOT_RECOVERABLE"
    assert control.owner_run_id == "run-a"


async def test_release_retry_cannot_clear_a_new_runs_ownership(control):
    first = await control.start("run-a", "rtsp_hang", None, 900)
    await control.recover("run-a", first.generation)
    await control.release("run-a", first.generation)
    await control.start("run-b", "rtsp_hang", None, 900)
    await control.release("run-a", first.generation)
    assert control.owner_run_id == "run-b"


async def test_stale_generation_is_rejected(control):
    receipt = await control.start("run-a", "camera_fail", None, 900)
    with pytest.raises(SimulatorControlError) as exc_info:
        await control.recover("run-a", "not-the-current-generation")
    assert exc_info.value.code == "SIMULATOR_STALE_GENERATION"
    # the receipt's own generation still works
    recovered = await control.recover("run-a", receipt.generation)
    assert recovered.recovery_confirmed is True


async def test_renew_persists_and_returns_receipt(control):
    receipt = await control.start("run-a", "camera_fail", None, 900)
    renewed = await control.renew("run-a", receipt.generation, 60)
    assert renewed.run_id == "run-a"
    assert renewed.generation == receipt.generation
    fetched = await control.status("run-a")
    assert fetched.generation == receipt.generation


async def test_restart_marks_unclosed_sessions_restarted_and_never_replays(topology, tmp_path):
    db_path = tmp_path / "control-restart.sqlite3"
    control, store, runtime = _build_control(topology, db_path.parent)
    control, store, runtime = _build_control(topology, tmp_path, suffix="restart")
    await control.start("run-a", "camera_fail", None, 900)
    assert runtime.simulator.state.devices["CAM-02"].fault == "poe_hang"

    # New process attaches to the same ledger file: boot generation bumps,
    # and the prior active session (still unclosed) must be marked restarted
    # with a fresh, fault-free engine -- never replaying the fault.
    new_simulator = FieldSimulator(topology, seed=1)
    new_runner = ScenarioRunner(new_simulator, load_scenarios(default_scenarios_path()))
    new_runtime = SimulatorRuntime(
        new_simulator, new_runner, FieldMetricsCollector(topology, "simulator"),
        emitter=EventEmitter(sink=lambda _line: None),
    )
    reopened_store = ControlStore(tmp_path / "control-restart.sqlite3")
    new_control = SimulatorControl(reopened_store, new_runtime)

    assert new_control.owner_run_id is None
    status = await new_control.status("run-a")
    assert status.phase == "restarted"
    assert status.failure_code == "SIMULATOR_RESTARTED"
    assert new_runtime.simulator.state.devices["CAM-02"].fault == "none"


async def test_crash_between_intent_and_confirmation_is_observable(control, topology, tmp_path):
    # Directly simulate a crash: intent committed, confirmation never happened.
    control.store.begin_session("run-crash", "camera_fail", None, 900, expires_at=None)
    row = control.store.get_session("run-crash")
    assert row["mutation_attempted"] == 1
    assert row["mutation_confirmed"] == 0
    assert row["phase"] == "starting"


async def test_unrelated_fault_is_preserved_across_a_second_rejected_start(control):
    await control.start("run-a", "camera_fail", None, 900)
    with pytest.raises(SimulatorControlError):
        await control.start("run-b", "power_fail", None, 900)
    # run-a's fault (and ownership) is untouched by the rejected run-b attempt.
    assert control.owner_run_id == "run-a"
    status = await control.status("run-a")
    assert status.phase == "active"


async def test_token_rejection_on_session_routes(topology, tmp_path):
    simulator = FieldSimulator(topology, seed=1)
    runner = ScenarioRunner(simulator, load_scenarios(default_scenarios_path()))
    runtime = SimulatorRuntime(
        simulator, runner, FieldMetricsCollector(topology, "simulator"),
        emitter=EventEmitter(sink=lambda _line: None),
    )
    store = ControlStore(tmp_path / "control-token.sqlite3")
    control = SimulatorControl(store, runtime)
    app = create_simulator_app(runtime, token="s3cret", run_loop=False, control=control)
    with TestClient(app) as client:
        resp = client.post("/sessions/run-a/start", json={"scenario_name": "camera_fail"})
        assert resp.status_code == 401
        resp = client.post(
            "/sessions/run-a/start",
            json={"scenario_name": "camera_fail"},
            headers={"X-Simulator-Token": "s3cret"},
        )
        assert resp.status_code == 200


async def test_legacy_routes_blocked_while_owned_but_work_when_unowned(topology, tmp_path):
    simulator = FieldSimulator(topology, seed=1)
    runner = ScenarioRunner(simulator, load_scenarios(default_scenarios_path()))
    runtime = SimulatorRuntime(
        simulator, runner, FieldMetricsCollector(topology, "simulator"),
        emitter=EventEmitter(sink=lambda _line: None),
    )
    store = ControlStore(tmp_path / "control-legacy.sqlite3")
    control = SimulatorControl(store, runtime)
    app = create_simulator_app(runtime, run_loop=False, control=control)
    with TestClient(app) as client:
        # Unowned: legacy scenario start and recover work.
        assert client.post("/scenarios/camera_fail/start").status_code == 202
        assert client.post("/recover").status_code == 202
        assert client.post("/devices/CAM-02/actions/reset_poe_port").status_code == 200

        started = client.post("/sessions/run-a/start", json={"scenario_name": "camera_fail"})
        assert started.status_code == 200
        generation = started.json()["generation"]

        # Owned: legacy mutating routes are blocked with 409.
        assert client.post("/scenarios/power_fail/start").status_code == 409
        assert client.post("/recover").status_code == 409
        assert client.post("/devices/CAM-02/actions/reset_poe_port").status_code == 409

        recovered = client.post("/sessions/run-a/recover", json={"generation": generation})
        assert recovered.status_code == 200
        assert client.post("/sessions/run-a/release", json={"generation": generation}).status_code == 204

        # Released: legacy routes work again.
        assert client.post("/recover").status_code == 202


async def test_unmanaged_active_fault_blocks_session_start(topology, tmp_path):
    simulator = FieldSimulator(topology, seed=1)
    runner = ScenarioRunner(simulator, load_scenarios(default_scenarios_path()))
    runtime = SimulatorRuntime(
        simulator, runner, FieldMetricsCollector(topology, "simulator"),
        emitter=EventEmitter(sink=lambda _line: None),
    )
    store = ControlStore(tmp_path / "control-unmanaged.sqlite3")
    control = SimulatorControl(store, runtime)
    app = create_simulator_app(runtime, run_loop=False, control=control)
    with TestClient(app) as client:
        assert client.post("/scenarios/camera_fail/start").status_code == 202
        resp = client.post("/sessions/run-a/start", json={"scenario_name": "power_fail"})
        assert resp.status_code == 409
