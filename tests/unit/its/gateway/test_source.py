from __future__ import annotations

from aiops_its.its.collector.events import diff_snapshots
from aiops_its.its.gateway.rtsp_probe import ProbeResult
from aiops_its.its.gateway.source import RealDeviceSource
from aiops_its.its.topology import parse_topology
from tests.unit.its.gateway.conftest import CABINET_OK, CAMERA_OK, FakeProber, publish, tcp_all_ok
from tests.unit.its.hybrid_doc import hybrid_document


def source(topology, bridge, clock, results, **kwargs):
    return RealDeviceSource(
        topology,
        bridge,
        FakeProber(results),
        tcp=tcp_all_ok,
        env={"LAB_CAM01_RTSP": "admin:pw"},
        clock=clock,
        **kwargs,
    )


def by_id(snapshot):
    return {item.device_id: item for item in snapshot.devices}


async def test_healthy_lab_cabinet(topology, bridge, clock):
    publish(bridge, "CB-LAB-01", CABINET_OK)
    publish(bridge, "TSC-LAB-01", {"phase": "green", "phase_faults": 0, "temperature_c": 36.0})
    publish(bridge, "CAM-LAB-02", {"stream_ok": True, "rssi": -58})
    real = source(topology, bridge, clock, {"192.168.0.101": CAMERA_OK, "192.168.0.102": CAMERA_OK})
    snapshot = await real.poll()

    assert {item.site for item in snapshot.devices} == {"lab-vdt"}
    devices = by_id(snapshot)
    assert devices["CAM-LAB-01"].up and devices["CAM-LAB-01"].bitrate_kbps == 1180.0
    assert devices["CAM-LAB-01"].baseline_bitrate_kbps == 1200.0
    assert devices["CAM-LAB-01"].poe_watts > 0
    assert devices["TSC-LAB-01"].up
    assert devices["TSC-LAB-01"].metrics == {"phase_faults": 0.0, "temperature_c": 36.0}
    cabinet = snapshot.cabinets[0]
    assert cabinet.reachable and cabinet.power_supply_ok and cabinet.temperature_celsius == 31.4
    assert [item.up for item in snapshot.switches] == [True]
    assert [item.up for item in snapshot.uplinks] == [True]
    # The credential comes from the env var named in the topology, never from the topology.
    assert ("192.168.0.101", 554, "/stream2", "admin:pw") in real.prober.calls
    assert snapshot.metadata["device_details"]["CAM-LAB-02"] == {
        "mqtt_status": "online",
        "stream_ok": True,
        "rssi": -58,
        "probe_stage": "ok",
    }


async def test_ip_camera_family_retains_baseline_for_real_traffic_camera(bridge, clock):
    document = hybrid_document()
    document["devices"]["CAM-LAB-01"]["type"] = "traffic_camera"
    topology = parse_topology(document)
    publish(bridge, "CB-LAB-01", CABINET_OK)
    real = source(topology, bridge, clock, {"192.168.0.101": CAMERA_OK})

    reading = by_id(await real.poll())["CAM-LAB-01"]
    assert reading.device_type == "traffic_camera"
    assert reading.up
    assert reading.bitrate_kbps == CAMERA_OK.bitrate_kbps
    assert reading.baseline_bitrate_kbps == 1200.0


async def test_one_broken_probe_does_not_drop_the_snapshot(topology, bridge, clock):
    publish(bridge, "CB-LAB-01", CABINET_OK)
    real = source(topology, bridge, clock, {"192.168.0.101": RuntimeError("boom"), "192.168.0.102": CAMERA_OK})
    devices = by_id(await real.poll())
    assert not devices["CAM-LAB-01"].up and devices["CAM-LAB-01"].bitrate_kbps is None
    assert devices["CAM-LAB-02"].up


async def test_silent_cabinet_monitor_is_unreachable_not_powerless(topology, bridge, clock):
    publish(bridge, "CB-LAB-01", CABINET_OK)
    real = source(topology, bridge, clock, {"192.168.0.101": CAMERA_OK})
    assert (await real.poll()).cabinets[0].reachable
    clock.now += 11
    assert not (await real.poll()).cabinets[0].reachable
    publish(bridge, "CB-LAB-01", CABINET_OK)
    publish(bridge, "CB-LAB-01", status="offline")
    assert not (await real.poll()).cabinets[0].reachable


async def test_mains_loss_and_open_relay_cut_port_power(topology, bridge, clock):
    publish(bridge, "CB-LAB-01", {**CABINET_OK, "relays": {"1": "closed", "2": "open"}})
    real = source(topology, bridge, clock, {"192.168.0.101": CAMERA_OK, "192.168.0.102": CAMERA_OK})
    devices = by_id(await real.poll())
    assert devices["CAM-LAB-01"].poe_watts > 0 and devices["CAM-LAB-02"].poe_watts == 0

    publish(bridge, "CB-LAB-01", {"mains_v": 0.4, "ups_battery_ratio": 0.9, "temperature_c": 30})
    snapshot = await real.poll()
    assert snapshot.cabinets[0].power_supply_ok is False
    assert all(item.poe_watts == 0 for item in snapshot.devices)


async def test_hung_stream_event_carries_probe_stage(topology, bridge, clock):
    publish(bridge, "CB-LAB-01", CABINET_OK)
    publish(bridge, "CAM-LAB-02", {"stream_ok": True, "rssi": -58})
    real = source(topology, bridge, clock, {"192.168.0.102": CAMERA_OK})
    before = await real.poll()
    publish(bridge, "CAM-LAB-02", {"stream_ok": False, "rssi": -60})
    real.prober.results["192.168.0.102"] = ProbeResult(stage="tcp_refused")
    after = await real.poll()

    [event] = [item for item in diff_snapshots(before, after) if item["device_id"] == "CAM-LAB-02"]
    assert event["event"] == "device_unreachable"
    assert event["probe_stage"] == "tcp_refused"
    assert event["mqtt_status"] == "online" and event["stream_ok"] is False
    assert "probe_stage=tcp_refused" in event["message"]


async def test_cabinet_monitor_loss_is_an_event_without_fake_power_transition(topology, bridge, clock):
    publish(bridge, "CB-LAB-01", CABINET_OK)
    real = source(topology, bridge, clock, {})
    before = await real.poll()
    publish(bridge, "CB-LAB-01", status="offline")
    after = await real.poll()
    events = [item["event"] for item in diff_snapshots(before, after) if item["cabinet_id"] == "CB-LAB-01"]
    assert "cabinet_telemetry_lost" in events
    assert "mains_lost" not in events


async def test_stale_controller_goes_down(topology, bridge, clock):
    publish(bridge, "CB-LAB-01", CABINET_OK)
    publish(bridge, "TSC-LAB-01", {"phase_faults": 4, "temperature_c": 40})
    real = source(topology, bridge, clock, {})
    assert by_id(await real.poll())["TSC-LAB-01"].metrics["phase_faults"] == 4
    clock.now += 6
    tsc = by_id(await real.poll())["TSC-LAB-01"]
    assert not tsc.up and tsc.metrics == {}


async def test_source_only_sees_real_sites(topology, bridge, clock):
    real = source(topology, bridge, clock, {})
    assert real.topology.sites_by_source("real") == ["lab-vdt"]
    assert "CAM-01" not in real.topology


async def test_host_reachability_separates_hung_firmware_from_dead_host(topology, bridge, clock):
    publish(bridge, "CB-LAB-01", CABINET_OK)
    publish(bridge, "CAM-LAB-02", {"stream_ok": False})
    real = source(
        topology,
        bridge,
        clock,
        {"192.168.0.101": ProbeResult(stage="tcp_timeout"), "192.168.0.102": ProbeResult(stage="tcp_refused")},
    )
    devices = by_id(await real.poll())
    assert devices["CAM-LAB-02"].host_reachable is True  # firmware hung: power cycle helps
    assert devices["CAM-LAB-01"].host_reachable is False  # no answer at all: power/cable
    assert devices["CAM-LAB-01"].up is False


async def test_rtsp_latency_rides_along_regardless_of_stream_health(topology, bridge, clock):
    publish(bridge, "CB-LAB-01", CABINET_OK)
    healthy_with_latency = ProbeResult(
        stage="ok", bitrate_kbps=1180.0, fps=15.0, frame_drop_ratio=0.0, frames=45,
        rtsp_response_latency_seconds=0.045, rtsp_latency_observed_at=clock.now,
    )
    # A camera whose stream is down (no_frames) but whose TCP-level RTSP
    # session still answered OPTIONS: latency must still be reported even
    # though `up` is False, because it is a diagnostic decoupled from
    # stream health, not a health gate itself.
    unhealthy_with_latency = ProbeResult(
        stage="no_frames", rtsp_response_latency_seconds=0.200, rtsp_latency_observed_at=clock.now,
    )
    real = source(
        topology, bridge, clock,
        {"192.168.0.101": healthy_with_latency, "192.168.0.102": unhealthy_with_latency},
    )
    devices = by_id(await real.poll())
    assert devices["CAM-LAB-01"].up
    assert devices["CAM-LAB-01"].rtsp_response_latency_seconds == 0.045
    assert devices["CAM-LAB-01"].rtsp_latency_observed_at == clock.now
    assert not devices["CAM-LAB-02"].up
    assert devices["CAM-LAB-02"].rtsp_response_latency_seconds == 0.200


async def test_missing_latency_does_not_affect_device_up(topology, bridge, clock):
    publish(bridge, "CB-LAB-01", CABINET_OK)
    real = source(topology, bridge, clock, {"192.168.0.101": CAMERA_OK, "192.168.0.102": CAMERA_OK})
    devices = by_id(await real.poll())
    assert devices["CAM-LAB-01"].up
    assert devices["CAM-LAB-01"].rtsp_response_latency_seconds is None
    assert devices["CAM-LAB-01"].rtsp_latency_observed_at is None


async def test_its_device_json_log_profile_keeps_probe_fields(topology, bridge, clock):
    import json

    from aiops_its.rca.log_profiles import default_log_profiles_path, load_log_profiles

    publish(bridge, "CB-LAB-01", CABINET_OK)
    publish(bridge, "CAM-LAB-02", {"stream_ok": False, "rssi": -61})
    real = source(topology, bridge, clock, {"192.168.0.102": CAMERA_OK})
    before = await real.poll()
    real.prober.results["192.168.0.102"] = ProbeResult(stage="rtsp_error")
    [event] = [e for e in diff_snapshots(before, await real.poll()) if e["device_id"] == "CAM-LAB-02"]

    profile = load_log_profiles(default_log_profiles_path()).get("its_device_json")
    parsed = profile.parse(json.dumps(event), labels={"service": "its-collector"})
    assert parsed["event_type"] == "device_unreachable"
    assert parsed["attributes"]["probe_stage"] == "rtsp_error"
    assert parsed["attributes"]["stream_ok"] is False and parsed["attributes"]["rssi"] == -61
