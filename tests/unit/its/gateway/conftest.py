from __future__ import annotations

import json

import pytest

from aiops_its.its.gateway.mqtt_bridge import MqttBridge
from aiops_its.its.gateway.rtsp_probe import ProbeResult
from tests.unit.its.hybrid_doc import hybrid_topology

NOW = 1_760_000_000.0


class Clock:
    def __init__(self, now: float = NOW) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


class FakeProber:
    """RTSP results per host; an Exception value is raised to simulate a broken probe."""

    def __init__(self, results: dict) -> None:
        self.results = results
        self.calls: list[tuple] = []

    async def probe(self, host, port, path, credential=None):
        self.calls.append((host, port, path, credential))
        result = self.results.get(host, ProbeResult(stage="tcp_timeout"))
        if isinstance(result, Exception):
            raise result
        return result


async def tcp_all_ok(host, port, *, timeout_seconds):
    return "ok"


def publish(bridge: MqttBridge, node: str, body: dict | None = None, *, status: str | None = "online") -> None:
    if status is not None:
        bridge.handle_message(f"its/lab-vdt/{node}/status", status)
    if body is not None:
        bridge.handle_message(f"its/lab-vdt/{node}/telemetry", json.dumps(body))


CABINET_OK = {
    "mains_v": 12.1,
    "power_supply_ok": True,
    "temperature_c": 31.4,
    "humidity_pct": 62,
    "fan_rpm": 2140,
    "ups_battery_ratio": 0.93,
    "relays": {"1": "closed", "2": "closed"},
}
CAMERA_OK = ProbeResult(stage="ok", bitrate_kbps=1180.0, fps=15.0, frame_drop_ratio=0.0, frames=45)


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def bridge(clock):
    return MqttBridge(host="broker", clock=clock)


@pytest.fixture
def topology():
    return hybrid_topology()
