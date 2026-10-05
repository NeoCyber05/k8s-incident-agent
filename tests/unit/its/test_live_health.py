from __future__ import annotations

import pytest

from aiops_its.its.live import LiveFieldState
from aiops_its.its.topology import default_topology_path, load_topology


@pytest.fixture
def topology():
    return load_topology(default_topology_path())


@pytest.mark.parametrize(
    "samples, node, expected, reason",
    [
        ({}, "CAM-01", "unknown", "Chưa có telemetry"),
        ({"CAM-01": {"its_device_up": 0}}, "CAM-01", "offline", "RTSP"),
        (
            {"CAM-01": {"its_device_up": 1, "its_camera_bitrate_kbps": 1800, "its_camera_bitrate_baseline_kbps": 4096}},
            "CAM-01",
            "degraded",
            "Bitrate còn 44%",
        ),
        ({"CAM-01": {"its_device_up": 1, "its_camera_frame_drop_ratio": 0.2}}, "CAM-01", "degraded", "Rớt khung hình"),
        ({"CB-01": {"its_cabinet_power_supply_ok": 0, "its_cabinet_ups_battery_ratio": 0.4}}, "CB-01", "degraded", "UPS (40%)"),
        ({"CB-01": {"its_cabinet_power_supply_ok": 0, "its_cabinet_ups_battery_ratio": 0}}, "CB-01", "offline", "UPS đã cạn"),
        ({"CB-01": {"its_cabinet_power_supply_ok": 1, "its_cabinet_temperature_celsius": 58}}, "CB-01", "degraded", "Nhiệt độ cao"),
        ({"CB-01": {"its_cabinet_power_supply_ok": 1, "its_cabinet_temperature_celsius": 67}}, "CB-01", "critical", "nguy hiểm"),
        ({"CB-01": {"its_cabinet_power_supply_ok": 1, "its_cabinet_fan_rpm": 0}}, "CB-01", "degraded", "Quạt"),
        ({"SW-01": {"its_switch_up": 0}}, "SW-01", "offline", "Switch"),
        ({"FIBER-NTS-01": {"its_uplink_up": 0}}, "FIBER-NTS-01", "offline", "Uplink"),
    ],
)
def test_health_classification(topology, samples, node, expected, reason):
    health, reasons = LiveFieldState(samples).health(topology, node)
    assert health == expected
    assert any(reason in item for item in reasons)


def test_healthy_nodes_have_no_reasons(topology):
    live = LiveFieldState(
        {
            "CAM-01": {"its_device_up": 1, "its_camera_bitrate_kbps": 4000, "its_camera_bitrate_baseline_kbps": 4096},
            "CB-01": {"its_cabinet_power_supply_ok": 1, "its_cabinet_temperature_celsius": 36, "its_cabinet_fan_rpm": 2400},
        }
    )
    assert live.health(topology, "CAM-01") == ("online", [])
    assert live.health(topology, "CB-01") == ("online", [])
