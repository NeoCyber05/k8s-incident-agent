from __future__ import annotations

import asyncio
import json

import pytest

from aiops_its.its.gateway.mqtt_bridge import BridgeNotConnected, CommandTimeout, MqttBridge


class Clock:
    def __init__(self, now: float = 1000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


class FakeClient:
    """Publishes land in ``published``; ``ack`` makes the bridge see the node's reply."""

    def __init__(self, bridge: MqttBridge, *, ack: str | None = "done") -> None:
        self.bridge = bridge
        self.ack = ack
        self.published: list[tuple[str, dict, int]] = []

    async def publish(self, topic: str, payload: str, qos: int = 0) -> None:
        body = json.loads(payload)
        self.published.append((topic, body, qos))
        if self.ack is not None:
            reply = {"command_id": body["command_id"], "status": self.ack}
            asyncio.get_running_loop().call_soon(self.bridge.handle_message, f"{topic}/ack", json.dumps(reply))


def test_telemetry_and_lwt_drive_freshness():
    clock = Clock()
    bridge = MqttBridge(host="broker", clock=clock)
    bridge.handle_message("its/lab-vdt/CB-LAB-01/status", b"online")
    bridge.handle_message("its/lab-vdt/CB-LAB-01/telemetry", b'{"temperature_c": 31.4, "power_supply_ok": true}')
    state = bridge.node("CB-LAB-01")
    assert state.site == "lab-vdt" and state.telemetry["temperature_c"] == 31.4
    assert state.fresh(clock.now + 5, 10)
    assert not state.fresh(clock.now + 11, 10)

    bridge.handle_message("its/lab-vdt/CB-LAB-01/status", b"offline")
    assert not bridge.node("CB-LAB-01").fresh(clock.now, 10)


def test_garbage_is_ignored():
    bridge = MqttBridge(host="broker")
    bridge.handle_message("its/lab-vdt/CB-LAB-01/telemetry", b"not json")
    bridge.handle_message("other/topic", b"{}")
    bridge.handle_message("its/x", b"{}")
    assert bridge.node("CB-LAB-01") is None or bridge.node("CB-LAB-01").telemetry == {}


async def test_command_waits_for_matching_ack():
    bridge = MqttBridge(host="broker")
    client = FakeClient(bridge)
    bridge.attach(client)
    ack = await bridge.publish_command("lab-vdt", "CB-LAB-01", {"action": "power_cycle", "relay": 2, "duration_s": 5})
    topic, body, qos = client.published[0]
    assert topic == "its/lab-vdt/CB-LAB-01/cmd" and qos == 1
    assert body["relay"] == 2 and body["command_id"] == ack["command_id"]
    assert ack["status"] == "done"


async def test_command_without_ack_times_out():
    bridge = MqttBridge(host="broker")
    bridge.attach(FakeClient(bridge, ack=None))
    with pytest.raises(CommandTimeout):
        await bridge.publish_command("lab-vdt", "CB-LAB-01", {"action": "power_cycle"}, timeout_seconds=0.05)
    assert bridge._pending == {}


async def test_command_needs_a_connection():
    with pytest.raises(BridgeNotConnected):
        await MqttBridge(host="broker").publish_command("lab-vdt", "CB-LAB-01", {})
