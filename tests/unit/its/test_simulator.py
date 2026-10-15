from __future__ import annotations

import json
import asyncio

from fastapi.testclient import TestClient
from prometheus_client import generate_latest
import pytest

from aiops_its.its.collector.events import EventEmitter, diff_snapshots
from aiops_its.its.collector.exporter import FieldMetricsCollector, build_registry
from aiops_its.its.collector.sources import HttpSimulatorSource, SimulatorSource
from aiops_its.its.simulator.app import SimulatorRuntime, create_simulator_app
from aiops_its.its.simulator.engine import FieldSimulator, SimulatorError
from aiops_its.its.simulator.scenarios import (
    ScenarioConfigurationError,
    ScenarioRunner,
    default_scenarios_path,
    load_scenarios,
    parse_scenarios,
    validate_against_topology,
)
from aiops_its.its.topology import default_topology_path, load_topology


class RecordingSink:
    def __init__(self):
        self.snapshots = []

    async def offer(self, snapshot):
        self.snapshots.append(snapshot)


def test_snapshot_reuses_switch_status_only_within_one_observation(monkeypatch):
    from unittest.mock import Mock

    topology = load_topology(default_topology_path(), profile='small')
    simulator = FieldSimulator(topology, seed=23)
    switch_up = Mock(wraps=simulator.switch_up)
    monkeypatch.setattr(simulator, 'switch_up', switch_up)
    first = simulator.snapshot(now=0)
    assert switch_up.call_count == len(topology.nodes('switch'))
    assert next(reading for reading in first.devices if reading.device_id == 'CAM-01').up
    switch_up.reset_mock()
    simulator.switch_fail('SW-01')
    second = simulator.snapshot(now=0)
    assert not next(reading for reading in second.devices if reading.device_id == 'CAM-01').up
    assert switch_up.call_count == len(topology.nodes('switch'))

def _telemetry_runtime(topology, sink):
    simulator = FieldSimulator(topology, seed=1)
    return SimulatorRuntime(
        simulator, ScenarioRunner(simulator, load_scenarios(default_scenarios_path())),
        FieldMetricsCollector(topology, "simulator"),
        emitter=EventEmitter(sink=lambda _line: None), telemetry_sink=sink,
    )


async def test_runtime_step_offers_snapshot_to_telemetry_sink(topology):
    sink = RecordingSink()
    runtime = _telemetry_runtime(topology, sink)
    await runtime.step(1.0)
    assert len(sink.snapshots) == 1
    assert sink.snapshots[0].devices
    # A custom sink without a drain hook remains usable during shutdown.
    async with create_simulator_app(runtime, run_loop=False).router.lifespan_context(None):
        pass


async def test_shutdown_drains_inflight_telemetry_sink(topology):
    import httpx
    from aiops_its.its.collector.telemetry_sink import HttpTelemetrySink

    entered, release, completed = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def handler(request):
        entered.set()
        await release.wait()
        completed.set()
        return httpx.Response(202)

    sink = HttpTelemetrySink("http://api:8000", "tok", transport=httpx.MockTransport(handler))
    runtime = _telemetry_runtime(topology, sink)
    lifespan = create_simulator_app(runtime, run_loop=False).router.lifespan_context(None)
    await lifespan.__aenter__()
    await asyncio.wait_for(entered.wait(), timeout=0.5)
    shutdown = asyncio.create_task(lifespan.__aexit__(None, None, None))
    try:
        await asyncio.sleep(0)
        assert not shutdown.done()
    finally:
        release.set()
        await asyncio.wait_for(shutdown, timeout=0.5)
        await sink.drain()
    assert completed.is_set()


@pytest.fixture
def topology():
    return load_topology(default_topology_path())


@pytest.fixture
def simulator(topology):
    return FieldSimulator(topology, seed=1)


def up_map(snapshot):
    return {item.device_id: item.up for item in snapshot.devices}


def test_healthy_field_reports_everything_up(simulator):
    snapshot = simulator.snapshot(now=0)
    assert all(up_map(snapshot).values())
    assert all(item.power_supply_ok for item in snapshot.cabinets)
    cam = next(item for item in snapshot.devices if item.device_id == "CAM-01")
    assert cam.bitrate_kbps == pytest.approx(4096, rel=0.15)


def test_grid_loss_is_bridged_by_ups_then_cascades_to_all_cabinet_devices(simulator):
    simulator.grid_off("CB-01", ups_remaining_ratio=0.05)  # 60s of a 20 min UPS
    snapshot = simulator.snapshot(now=0)
    cabinet = next(item for item in snapshot.cabinets if item.cabinet_id == "CB-01")
    assert cabinet.power_supply_ok is False
    assert all(up_map(snapshot)[device] for device in ("CAM-01", "CAM-02", "IOT-01"))

    simulator.advance(61)
    snapshot = simulator.snapshot(now=61)
    ups = up_map(snapshot)
    assert not any(ups[device] for device in ("CAM-01", "CAM-02", "IOT-01"))
    assert all(ups[device] for device in ("CAM-03", "CAM-04", "IOT-02"))
    switch = next(item for item in snapshot.switches if item.switch_id == "SW-01")
    assert switch.up is False
    down_cam = next(item for item in snapshot.devices if item.device_id == "CAM-01")
    assert down_cam.bitrate_kbps is None and down_cam.poe_watts == 0.0


def test_uplink_cut_keeps_power_but_makes_site_unreachable(simulator):
    simulator.uplink_down("FIBER-NTS-01")
    snapshot = simulator.snapshot(now=0)
    ups = up_map(snapshot)
    assert not ups["CAM-01"] and ups["CAM-03"]
    cam = next(item for item in snapshot.devices if item.device_id == "CAM-01")
    assert cam.poe_watts > 0  # PoE still powered; only the backhaul is gone


def test_fan_failure_heats_cabinet_past_both_thresholds(simulator):
    simulator.fan_fail("CB-01")
    simulator.advance(120)
    assert simulator.state.cabinets["CB-01"].temperature > 55
    simulator.advance(240)
    assert simulator.state.cabinets["CB-01"].temperature > 65
    assert all(up_map(simulator.snapshot(now=0)).values())


def test_lens_degradation_lowers_bitrate(simulator):
    simulator.lens_degrade("CAM-01", drop_per_minute=0.05)
    simulator.advance(600)
    cam = next(item for item in simulator.snapshot(now=0).devices if item.device_id == "CAM-01")
    assert cam.bitrate_kbps < 4096 * 0.6


@pytest.mark.parametrize("device_id", ["TRAFFIC_CAMERA-01", "ANPR-01"])
def test_every_ip_camera_family_device_reports_stream_quality(simulator, device_id):
    reading = next(item for item in simulator.snapshot(now=0).devices if item.device_id == device_id)
    assert reading.bitrate_kbps is not None
    assert reading.baseline_bitrate_kbps is not None
    assert reading.rtsp_response_latency_seconds is not None


def test_lens_degradation_accepts_any_ip_camera(simulator):
    simulator.lens_degrade("TRAFFIC_CAMERA-01", drop_per_minute=0.05)
    simulator.latency_fault("ANPR-01")


def test_lens_degradation_still_rejects_non_cameras(simulator):
    with pytest.raises(SimulatorError, match="not a camera"):
        simulator.lens_degrade("TSC-01")


def test_reset_poe_recovers_hung_camera_but_not_hardware_fault(simulator):
    simulator.device_fail("CAM-02", "poe_hang")
    assert simulator.reset_poe_port("CAM-02")["recovered"] is True
    assert simulator.device_up("CAM-02")
    simulator.device_fail("CAM-02", "hardware")
    assert simulator.reset_poe_port("CAM-02")["recovered"] is False
    assert not simulator.device_up("CAM-02")


def test_cameras_report_a_seeded_rtsp_latency(simulator):
    snapshot = simulator.snapshot(now=0)
    cam = next(item for item in snapshot.devices if item.device_id == "CAM-01")
    assert cam.rtsp_response_latency_seconds is not None
    assert 0.0 < cam.rtsp_response_latency_seconds < 0.2
    assert cam.rtsp_latency_observed_at == 0


def test_latency_fault_spikes_one_camera_without_touching_peers_or_up(simulator):
    before = {item.device_id: item.rtsp_response_latency_seconds for item in simulator.snapshot(now=0).devices}
    simulator.latency_fault("CAM-01")
    after_devices = {item.device_id: item for item in simulator.snapshot(now=0).devices}
    assert after_devices["CAM-01"].rtsp_response_latency_seconds > before["CAM-01"] * 3
    assert after_devices["CAM-01"].up
    assert after_devices["CAM-01"].bitrate_kbps == pytest.approx(4096, rel=0.15)
    assert after_devices["CAM-02"].rtsp_response_latency_seconds == pytest.approx(before["CAM-02"], rel=0.5)

    simulator.latency_fault("CAM-01", enabled=False)
    recovered = next(item for item in simulator.snapshot(now=0).devices if item.device_id == "CAM-01")
    assert recovered.rtsp_response_latency_seconds < after_devices["CAM-01"].rtsp_response_latency_seconds


def test_latency_fault_rejects_non_camera_devices(simulator):
    with pytest.raises(SimulatorError):
        simulator.latency_fault("IOT-01")


def test_recover_clears_latency_fault(simulator):
    simulator.latency_fault("CAM-01")
    simulator.recover()
    assert simulator.state.devices["CAM-01"].latency_faulted is False


def test_invalid_targets_are_rejected(simulator):
    with pytest.raises(SimulatorError):
        simulator.grid_off("CAM-01")
    with pytest.raises(SimulatorError):
        simulator.lens_degrade("IOT-01")


def test_scenario_catalog_is_valid_and_targets_exist(simulator):
    catalog = load_scenarios(default_scenarios_path())
    validate_against_topology(catalog, simulator)
    assert {"power_fail", "camera_fail", "uplink_cut", "out_of_order", "overheat"} <= set(catalog)


def test_scenario_steps_apply_on_schedule(simulator):
    runner = ScenarioRunner(simulator, load_scenarios(default_scenarios_path()))
    runner.start("out_of_order")
    assert not simulator.device_up("CAM-01")
    assert simulator.state.cabinets["CB-01"].grid_ok
    simulator.advance(46)
    runner.tick()
    assert not simulator.state.cabinets["CB-01"].grid_ok
    assert not runner.active
    runner.recover()
    assert simulator.device_up("CAM-01")


def test_same_seed_gives_identical_readings(topology):
    def run():
        sim = FieldSimulator(topology, seed=3)
        runner = ScenarioRunner(sim, load_scenarios(default_scenarios_path()))
        runner.start("lens_degrade")
        readings = []
        for second in range(5):
            sim.advance(1)
            runner.tick()
            readings.append(sim.snapshot(now=second).to_dict())
        return readings

    assert run() == run()


def test_invalid_scenario_definitions_fail():
    with pytest.raises(ScenarioConfigurationError, match="unknown action"):
        parse_scenarios({"scenarios": {"x": {"steps": [{"action": "rm_rf", "target": "CB-01"}]}}})
    with pytest.raises(ScenarioConfigurationError, match="requires a target"):
        parse_scenarios({"scenarios": {"x": {"steps": [{"action": "grid_off"}]}}})


def test_exporter_emits_metric_contract(topology, simulator):
    collector = FieldMetricsCollector(topology, source_name="simulator")
    collector.update(simulator.snapshot(now=1_700_000_000))
    text = generate_latest(build_registry(collector)).decode()
    for name in (
        "its_device_up",
        "its_device_info",
        "its_camera_bitrate_kbps",
        "its_camera_bitrate_baseline_kbps",
        "its_camera_frame_drop_ratio",
        "its_cabinet_power_supply_ok",
        "its_cabinet_ups_battery_ratio",
        "its_cabinet_temperature_celsius",
        "its_cabinet_fan_rpm",
        "its_switch_port_poe_watts",
        "its_switch_up",
        "its_uplink_up",
        "its_collector_last_poll_timestamp_seconds",
    ):
        assert f"\n{name}{{" in text or text.startswith(f"{name}{{"), name
    assert 'its_device_up{cabinet_id="CB-01",device_family="ip_camera",device_id="CAM-01",device_type="camera",site="nga-tu-so",switch_id="SW-01"} 1.0' in text


def test_exporter_before_first_poll_exposes_only_static_info(topology):
    text = generate_latest(build_registry(FieldMetricsCollector(topology, "simulator"))).decode()
    assert "its_device_info{" in text
    assert "its_device_up{" not in text


def test_events_describe_power_cascade(simulator):
    before = simulator.snapshot(now=0)
    simulator.grid_off("CB-01", ups_remaining_ratio=0.0)
    after = simulator.snapshot(now=5)
    events = diff_snapshots(before, after)
    kinds = {(item["event"], item["device_id"]) for item in events}
    assert ("mains_lost", "CB-01") in kinds
    assert ("switch_unreachable", "SW-01") in kinds
    assert ("device_unreachable", "CAM-01") in kinds
    lines = []
    emitter = EventEmitter(sink=lines.append)
    emitter.observe(before)
    emitter.observe(after)
    assert all(json.loads(line)["site"] == "nga-tu-so" for line in lines)


async def test_simulator_source_returns_none_when_stalled(simulator):
    source = SimulatorSource(simulator)
    assert await source.poll() is not None
    simulator.collector_stall(True)
    assert await source.poll() is None


def build_app(topology, token=""):
    simulator = FieldSimulator(topology, seed=1)
    runner = ScenarioRunner(simulator, load_scenarios(default_scenarios_path()))
    metrics = FieldMetricsCollector(topology, "simulator")
    runtime = SimulatorRuntime(simulator, runner, metrics, emitter=EventEmitter(sink=lambda _line: None))
    return create_simulator_app(runtime, token=token, run_loop=False), simulator


def test_control_api_drives_scenarios_and_actions(topology):
    app, simulator = build_app(topology)
    with TestClient(app) as client:
        assert client.get("/healthz").json()["status"] == "ok"
        assert len(client.get("/scenarios").json()["scenarios"]) >= 8
        assert client.post("/scenarios/camera_fail/start").status_code == 202
        state = client.get("/state").json()
        assert state["faults"]["devices"]["CAM-02"]["fault"] == "poe_hang"
        result = client.post("/devices/CAM-02/actions/reset_poe_port").json()
        assert result["recovered"] is True and result["up"] is True
        assert client.post("/scenarios/nope/start").status_code == 404
        assert client.post("/devices/CAM-02/actions/format_disk").status_code == 404
        assert client.post("/recover").status_code == 202


def test_control_api_records_work_orders(topology):
    app, _ = build_app(topology, token="s3cret")
    order = {"node_id": "CB-01", "category": "power", "priority": "P1", "summary": "Mains lost"}
    headers = {"X-Simulator-Token": "s3cret"}
    with TestClient(app) as client:
        assert client.post("/work-orders", json=order).status_code == 401
        created = client.post("/work-orders", json=order, headers=headers)
        assert created.status_code == 201
        assert created.json()["work_order_id"] == "WO-00001"
        assert created.json()["site"] == "nga-tu-so"
        missing = client.post("/work-orders", json={**order, "node_id": "CB-99"}, headers=headers)
        assert missing.status_code == 404
        assert [item["node_id"] for item in client.get("/work-orders").json()["work_orders"]] == ["CB-01"]


def test_control_api_requires_token_when_configured(topology):
    app, _ = build_app(topology, token="s3cret")
    with TestClient(app) as client:
        assert client.post("/recover").status_code == 401
        assert client.post("/recover", headers={"X-Simulator-Token": "s3cret"}).status_code == 202
        assert client.get("/state").status_code == 200


async def test_http_source_reads_remote_snapshot(topology):
    import httpx

    simulator = FieldSimulator(topology, seed=1)
    body = {"snapshot": simulator.snapshot(now=10).to_dict(), "collector_stalled": False}
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=body))
    snapshot = await HttpSimulatorSource("http://sim", transport=transport).poll()
    assert snapshot.taken_at == 10
    assert len(snapshot.devices) == len(topology.devices())


def test_simulator_skips_real_telemetry_sites():
    from tests.unit.its.hybrid_doc import hybrid_topology

    simulator = FieldSimulator(hybrid_topology())
    snapshot = simulator.snapshot()
    assert all(reading.site != "lab-vdt" for reading in snapshot.devices)
    assert all(reading.site != "lab-vdt" for reading in snapshot.cabinets)
    assert "CAM-LAB-02" not in simulator.state.devices
    with pytest.raises(SimulatorError):
        simulator.reset_poe_port("CAM-LAB-02")
    simulator.set_topology(hybrid_topology())
    assert "CB-LAB-01" not in simulator.state.cabinets


def _small_sim():
    topology = load_topology(default_topology_path(), profile="small")
    return topology, FieldSimulator(topology, seed=1)


def test_uplink_failover_moves_switches_to_a_healthy_spare():
    _, sim = _small_sim()
    sim.uplink_down("FIBER-MD-01")
    assert not sim.device_up("CAM-11")
    result = sim.switch_uplink_failover("mai-dich")
    assert result["moved"] == {"SW-06": "LTE-MD-01", "SW-06-IOT": "LTE-MD-01"}
    assert result["recovered"] is True
    assert sim.device_up("CAM-11")
    sim.recover()
    assert sim.state.uplink_override == {}


def test_failover_without_spare_uplink_is_rejected():
    topology, sim = _small_sim()
    uplink = next(u for u in topology.nodes("uplink") if u.site_id != "mai-dich" and topology.children(u.id))
    sim.uplink_down(uplink.id)
    with pytest.raises(SimulatorError, match="backup"):
        sim.switch_uplink_failover(uplink.site_id)
    assert sim.state.uplink_override == {}


def test_failover_preserves_surviving_overrides_when_topology_changes():
    topology, sim = _small_sim()
    sim.uplink_down("FIBER-MD-01")
    sim.switch_uplink_failover("mai-dich")
    sim.set_topology(topology)
    assert sim.state.uplink_override == {"SW-06": "LTE-MD-01", "SW-06-IOT": "LTE-MD-01"}
    assert sim.device_up("CAM-11")
    sim.uplink_down("LTE-MD-01")
    assert not sim.device_up("CAM-11")


@pytest.mark.parametrize("action", ["reboot_device", "reset_poe_port"])
def test_remote_actions_can_take_the_device_offline_while_restarting(action):
    _, sim = _small_sim()
    result = getattr(sim, action)("CAM-11", downtime_s=60)
    assert result["up"] is False
    reading = next(d for d in sim.snapshot().devices if d.device_id == "CAM-11")
    assert reading.up is False and reading.host_reachable is False
    sim.advance(61)
    assert sim.device_up("CAM-11")
    assert next(d for d in sim.snapshot().devices if d.device_id == "CAM-11").host_reachable is True
    sim.device_fail("CAM-11")
    assert sim.reset_poe_port("CAM-11")["up"] is True


@pytest.mark.parametrize("action", ["reboot_device", "reset_poe_port"])
@pytest.mark.parametrize("duration", [float("nan"), float("inf"), float("-inf"), "bad"])
def test_restarting_rejects_invalid_downtime_without_clearing_fault(action, duration):
    _, sim = _small_sim()
    sim.device_fail("CAM-11")
    with pytest.raises(SimulatorError, match="downtime_s"):
        getattr(sim, action)("CAM-11", downtime_s=duration)
    assert sim.state.devices["CAM-11"].fault == "poe_hang"
