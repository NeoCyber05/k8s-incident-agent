from __future__ import annotations

from prometheus_client import generate_latest

from aiops_its.its.collector.exporter import FieldMetricsCollector, build_registry
from aiops_its.its.readings import CabinetReading, DeviceReading, FieldSnapshot, SwitchReading
from aiops_its.its.simulator.engine import FieldSimulator
from tests.unit.its.hybrid_doc import hybrid_topology


def _text(collector: FieldMetricsCollector) -> str:
    return generate_latest(build_registry(collector)).decode()


def _lab_snapshot(*, reachable: bool) -> FieldSnapshot:
    return FieldSnapshot(
        taken_at=1_760_000_000.0,
        devices=(
            DeviceReading(
                device_id="CAM-LAB-01", device_type="camera", site="lab-vdt", cabinet_id="CB-LAB-01",
                switch_id="SW-LAB-01", port="1", up=True, poe_watts=9.5, bitrate_kbps=1180.0,
                baseline_bitrate_kbps=1200.0, fps=15.0, frame_drop_ratio=0.0,
            ),
        ),
        cabinets=(
            CabinetReading(
                cabinet_id="CB-LAB-01", site="lab-vdt", power_supply_ok=True, ups_battery_ratio=0.93,
                temperature_celsius=31.4, fan_rpm=2140.0, reachable=reachable,
            ),
        ),
        switches=(SwitchReading(switch_id="SW-LAB-01", site="lab-vdt", cabinet_id="CB-LAB-01", up=True),),
    )


def test_unreachable_cabinet_withholds_sensor_series():
    collector = FieldMetricsCollector(hybrid_topology(), "real", telemetry_source="real")
    collector.update(_lab_snapshot(reachable=False))
    text = _text(collector)
    assert 'its_cabinet_telemetry_up{cabinet_id="CB-LAB-01",site="lab-vdt"} 0.0' in text
    assert "its_cabinet_power_supply_ok{" not in text
    assert "its_cabinet_temperature_celsius{" not in text
    assert 'its_device_up{cabinet_id="CB-LAB-01"' in text


def test_reachable_cabinet_exports_telemetry_up_and_sensors():
    collector = FieldMetricsCollector(hybrid_topology(), "real", telemetry_source="real")
    collector.update(_lab_snapshot(reachable=True))
    text = _text(collector)
    assert 'its_cabinet_telemetry_up{cabinet_id="CB-LAB-01",site="lab-vdt"} 1.0' in text
    assert 'its_cabinet_temperature_celsius{cabinet_id="CB-LAB-01",site="lab-vdt"} 31.4' in text


def test_gateway_exports_only_real_sites():
    collector = FieldMetricsCollector(hybrid_topology(), "real", telemetry_source="real")
    collector.update(_lab_snapshot(reachable=True))
    text = _text(collector)
    assert 'its_device_info{device_id="CAM-LAB-01"' in text
    assert 'device_id="CAM-01"' not in text
    assert 'device_id="TSC-01"' not in text


def test_simulator_exports_no_real_site_series():
    topology = hybrid_topology()
    simulator = FieldSimulator(topology)
    collector = FieldMetricsCollector(topology, "simulator", telemetry_source="simulator")
    # A stray real-site reading (e.g. a merged snapshot) is dropped as well.
    snapshot = simulator.snapshot()
    collector.update(
        FieldSnapshot(
            taken_at=snapshot.taken_at,
            devices=snapshot.devices + _lab_snapshot(reachable=True).devices,
            cabinets=snapshot.cabinets,
            switches=snapshot.switches,
            uplinks=snapshot.uplinks,
        )
    )
    text = _text(collector)
    assert "lab-vdt" not in text
    assert "LAB-" not in text
    assert 'its_device_info{device_id="CAM-01"' in text


def test_unfiltered_collector_keeps_legacy_behaviour():
    topology = hybrid_topology()
    collector = FieldMetricsCollector(topology, "simulator")
    collector.update(_lab_snapshot(reachable=True))
    text = _text(collector)
    assert 'its_device_info{device_id="CAM-LAB-01"' in text
    assert 'its_device_info{device_id="CAM-01"' in text


def test_device_up_carries_catalog_family_in_metric_label_order():
    from aiops_its.its.topology import default_topology_path, load_topology

    topology = load_topology(default_topology_path())
    collector = FieldMetricsCollector(topology, "its-simulator")
    collector.update(FieldSimulator(topology, seed=1).snapshot(now=0))

    up = next(metric for metric in collector.collect() if metric.name == "its_device_up")
    assert list(up.samples[0].labels) == [
        "device_id", "device_type", "device_family", "site", "cabinet_id", "switch_id"
    ]
    samples = {sample.labels["device_id"]: sample.labels for sample in up.samples}
    assert samples["CAM-01"]["device_family"] == "ip_camera"
    assert samples["TRAFFIC_CAMERA-01"]["device_family"] == "ip_camera"
    assert samples["ANPR-01"]["device_family"] == "ip_camera"
    assert samples["TSC-01"]["device_family"] == "signal_controller"


def test_cabinet_reading_from_dict_defaults_to_reachable():
    snapshot = FieldSnapshot.from_dict(
        {
            "taken_at": 1.0,
            "cabinets": [
                {"cabinet_id": "CB-01", "site": "s", "power_supply_ok": True, "ups_battery_ratio": 1.0,
                 "temperature_celsius": 30.0, "fan_rpm": 2000.0}
            ],
        }
    )
    assert snapshot.cabinets[0].reachable is True


def test_rtsp_latency_is_exported_only_when_measured():
    snapshot = _lab_snapshot(reachable=True)
    with_latency = DeviceReading(
        device_id="CAM-LAB-02", device_type="camera", site="lab-vdt", cabinet_id="CB-LAB-01",
        switch_id="SW-LAB-01", port="2", up=True,
        rtsp_response_latency_seconds=0.047, rtsp_latency_observed_at=1_760_000_000.0,
    )
    collector = FieldMetricsCollector(hybrid_topology(), "real", telemetry_source="real")
    collector.update(FieldSnapshot(taken_at=snapshot.taken_at, devices=snapshot.devices + (with_latency,)))
    text = _text(collector)
    assert 'its_camera_rtsp_response_latency_seconds{cabinet_id="CB-LAB-01",device_id="CAM-LAB-02",site="lab-vdt"} 0.047' in text
    assert 'its_camera_rtsp_latency_observed_at_timestamp_seconds{cabinet_id="CB-LAB-01",device_id="CAM-LAB-02",site="lab-vdt"} 1.76e+09' in text
    assert 'its_camera_rtsp_response_latency_seconds{cabinet_id="CB-LAB-01",device_id="CAM-LAB-01"' not in text


def test_host_reachability_is_exported_only_when_known():
    snapshot = _lab_snapshot(reachable=True)
    down = DeviceReading(
        device_id="CAM-LAB-02", device_type="camera", site="lab-vdt", cabinet_id="CB-LAB-01",
        switch_id="SW-LAB-01", port="2", up=False, host_reachable=True,
    )
    collector = FieldMetricsCollector(hybrid_topology(), "real", telemetry_source="real")
    collector.update(FieldSnapshot(taken_at=snapshot.taken_at, devices=snapshot.devices + (down,)))
    text = _text(collector)
    assert 'its_device_host_reachable{cabinet_id="CB-LAB-01",device_id="CAM-LAB-02",site="lab-vdt"} 1.0' in text
    assert 'its_device_host_reachable{cabinet_id="CB-LAB-01",device_id="CAM-LAB-01"' not in text
