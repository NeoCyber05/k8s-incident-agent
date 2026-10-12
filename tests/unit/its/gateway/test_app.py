from __future__ import annotations

import asyncio
import json

from fastapi.testclient import TestClient
import pytest

from aiops_its.its.collector.exporter import FieldMetricsCollector
from aiops_its.its.gateway.app import GatewayRuntime, WorkOrderStore, create_gateway_app
from aiops_its.its.gateway.source import RealDeviceSource
from tests.unit.its.gateway.conftest import CABINET_OK, CAMERA_OK, FakeProber, publish, tcp_all_ok


class RecordingSink:
    def __init__(self):
        self.snapshots = []

    async def offer(self, snapshot):
        self.snapshots.append(snapshot)


async def test_step_offers_snapshot_to_telemetry_sink(runtime):
    sink = RecordingSink()
    runtime.telemetry_sink = sink
    await runtime.step()
    assert len(sink.snapshots) == 1
    assert sink.snapshots[0] is runtime.snapshot
    async with create_gateway_app(runtime, run_loop=False).router.lifespan_context(None):
        pass


async def test_shutdown_drains_inflight_telemetry_sink(runtime):
    import httpx
    from aiops_its.its.collector.telemetry_sink import HttpTelemetrySink

    entered, release, completed = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def handler(request):
        entered.set()
        await release.wait()
        completed.set()
        return httpx.Response(202)

    sink = HttpTelemetrySink("http://api:8000", "tok", transport=httpx.MockTransport(handler))
    runtime.telemetry_sink = sink
    lifespan = create_gateway_app(runtime, run_loop=False).router.lifespan_context(None)
    await lifespan.__aenter__()
    await runtime.step()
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


class AckingClient:
    def __init__(self, bridge, status="done"):
        self.bridge = bridge
        self.status = status
        self.published = []

    async def publish(self, topic, payload, qos=0):
        body = json.loads(payload)
        self.published.append((topic, body))
        if self.status is not None:
            reply = json.dumps({"command_id": body["command_id"], "status": self.status, "detail": "relay busy"})
            asyncio.get_running_loop().call_soon(self.bridge.handle_message, f"{topic}/ack", reply)


@pytest.fixture
def runtime(topology, bridge, clock, tmp_path):
    publish(bridge, "CB-LAB-01", CABINET_OK)
    source = RealDeviceSource(
        topology, bridge, FakeProber({"192.168.0.101": CAMERA_OK}), tcp=tcp_all_ok, env={}, clock=clock
    )
    metrics = FieldMetricsCollector(topology, "real", telemetry_source="real")
    return GatewayRuntime(
        source,
        bridge,
        metrics,
        work_orders=WorkOrderStore(tmp_path / "wo.json"),
        command_timeout_seconds=0.2,
    )


def client(runtime, token=""):
    return TestClient(create_gateway_app(runtime, token=token, run_loop=False))


def test_reset_poe_power_cycles_the_feeding_relay(runtime, bridge):
    mqtt = AckingClient(bridge)
    bridge.attach(mqtt)
    response = client(runtime).post("/devices/CAM-LAB-02/actions/reset_poe_port")
    assert response.status_code == 200, response.text
    [(topic, body)] = mqtt.published
    assert topic == "its/lab-vdt/CB-LAB-01/cmd"
    assert body["action"] == "power_cycle" and body["relay"] == 2 and body["duration_s"] == 5
    assert response.json()["command_id"] == body["command_id"]


def test_action_errors_map_to_http_status(runtime, bridge):
    api = client(runtime)
    assert api.post("/devices/CAM-LAB-01/actions/reset_poe_port").status_code == 503  # no broker
    bridge.attach(AckingClient(bridge, status=None))
    assert api.post("/devices/CAM-LAB-01/actions/reboot_device").status_code == 504  # no ack
    bridge.attach(AckingClient(bridge, status="rejected"))
    assert api.post("/devices/CAM-LAB-01/actions/reboot_device").status_code == 502
    bridge.attach(AckingClient(bridge))
    assert api.post("/devices/TSC-LAB-01/actions/reset_poe_port").status_code == 409  # catalog forbids
    assert api.post("/devices/TSC-LAB-01/actions/reboot_device").status_code == 409  # no relay
    assert api.post("/devices/CAM-01/actions/reboot_device").status_code == 404  # simulated site
    assert api.post("/devices/CAM-LAB-01/actions/format_disk").status_code == 404


def test_token_guards_mutations(runtime):
    api = client(runtime, token="s3cret")
    assert api.post("/devices/CAM-LAB-01/actions/reboot_device").status_code == 401
    order = {"node_id": "CB-LAB-01", "category": "cooling", "priority": "P2", "summary": "check fan"}
    assert api.post("/work-orders", json=order).status_code == 401
    assert api.post("/work-orders", json=order, headers={"X-Simulator-Token": "s3cret"}).status_code == 201


def test_work_orders_persist(runtime, tmp_path):
    api = client(runtime)
    order = {"node_id": "CAM-LAB-01", "category": "device_hardware", "priority": "P2", "summary": "cable?"}
    created = api.post("/work-orders", json=order).json()
    assert created["work_order_id"] == "FWO-00001" and created["site"] == "lab-vdt"
    assert api.post("/work-orders", json={**order, "node_id": "CAM-01"}).status_code == 404
    assert WorkOrderStore(tmp_path / "wo.json").orders[0]["node_id"] == "CAM-LAB-01"
    assert api.get("/work-orders").json()["work_orders"][0]["work_order_id"] == "FWO-00001"


async def test_step_exports_snapshot(runtime):
    await runtime.step()
    snapshot = runtime.snapshot
    assert {item.device_id for item in snapshot.devices} == {"CAM-LAB-01", "CAM-LAB-02", "TSC-LAB-01"}
    body = client(runtime).get("/state").json()
    assert body["sites"] == ["lab-vdt"] and body["snapshot"]["taken_at"] == snapshot.taken_at
