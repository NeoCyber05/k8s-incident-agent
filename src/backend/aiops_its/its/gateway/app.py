"""Field gateway runtime and control API for ``telemetry_source: real`` sites.

The API mirrors the simulator's (``/healthz``, ``/state``,
``/devices/{id}/actions/{action}``, ``/work-orders``) so ``ItsFieldClient``
and the ITS action executor need no gateway-specific code. A PoE reset or
reboot of a real device becomes an MQTT ``power_cycle`` of the cabinet relay
that feeds it (``power_relay``), acknowledged by the cabinet monitor.
"""

from __future__ import annotations

import asyncio
import contextlib
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import secrets
from typing import Any
import uuid

from fastapi import FastAPI, Header, HTTPException

from aiops_its.its.collector.events import EventEmitter
from aiops_its.its.collector.exporter import FieldMetricsCollector
from aiops_its.its.collector.telemetry_sink import TelemetrySink
from aiops_its.its.gateway.mqtt_bridge import BridgeNotConnected, CommandTimeout, MqttBridge
from aiops_its.its.gateway.source import RealDeviceSource
from aiops_its.its.inventory.sync import InventorySync
from aiops_its.its.readings import FieldSnapshot
from aiops_its.its.simulator.app import WorkOrderRequest
from aiops_its.its.topology import Topology
from aiops_its.platform_kernel.observability import get_logger

logger = get_logger("aiops_its.its.gateway.app")

# Both remediation actions physically mean "cut the device's power for a few seconds".
DEVICE_ACTIONS = frozenset({"reset_poe_port", "reboot_device"})
POWER_CYCLE_SECONDS = 5
MAX_WORK_ORDERS = 500


class WorkOrderStore:
    """Small JSON-file store; a real deployment forwards to the maintenance system instead."""

    def __init__(self, path: str | Path | None) -> None:
        self.path = Path(path) if path else None
        self.orders: list[dict[str, Any]] = []
        if self.path is not None and self.path.exists():
            try:
                self.orders = list(json.loads(self.path.read_text(encoding="utf-8")))
            except (OSError, ValueError) as exc:
                logger.warning(f"Ignoring unreadable work-order file {self.path}: {exc}")

    def add(self, order: dict[str, Any]) -> dict[str, Any]:
        stored = {"work_order_id": f"FWO-{len(self.orders) + 1:05d}", **order}
        self.orders = [*self.orders, stored][-MAX_WORK_ORDERS:]
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.orders, ensure_ascii=False, indent=1), encoding="utf-8")
        return stored


class GatewayRuntime:
    def __init__(
        self,
        source: RealDeviceSource,
        bridge: MqttBridge,
        metrics: FieldMetricsCollector,
        *,
        emitter: EventEmitter | None = None,
        inventory: InventorySync | None = None,
        work_orders: WorkOrderStore | None = None,
        poll_seconds: float = 5.0,
        inventory_interval_seconds: float = 10.0,
        command_timeout_seconds: float = 10.0,
        run_bridge: bool = True,
        telemetry_sink: TelemetrySink | None = None,
    ) -> None:
        self.source = source
        self.bridge = bridge
        self.metrics = metrics
        self.emitter = emitter or EventEmitter()
        self.inventory = inventory
        self.work_orders = work_orders or WorkOrderStore(None)
        self.poll_seconds = poll_seconds
        self.inventory_interval_seconds = inventory_interval_seconds
        self.command_timeout_seconds = command_timeout_seconds
        self.run_bridge = run_bridge
        self.telemetry_sink = telemetry_sink
        self.snapshot: FieldSnapshot | None = None
        self._since_inventory_check = 0.0

    @property
    def topology(self) -> Topology:
        return self.source.topology

    def set_topology(self, topology: Topology) -> None:
        self.source.topology = topology
        self.metrics.topology = topology

    async def step(self) -> None:
        await self._sync_inventory()
        snapshot = await self.source.poll()
        if snapshot is None:
            return
        self.snapshot = snapshot
        self.metrics.update(snapshot)
        self.emitter.observe(snapshot)
        if self.telemetry_sink is not None:
            await self.telemetry_sink.offer(snapshot)

    async def _sync_inventory(self) -> None:
        if self.inventory is None:
            return
        self._since_inventory_check += self.poll_seconds
        if self._since_inventory_check < self.inventory_interval_seconds:
            return
        self._since_inventory_check = 0.0
        topology = await self.inventory.fetch()
        if topology is not None:
            self.set_topology(topology)

    async def run_forever(self) -> None:
        while True:
            try:
                await self.step()
            except Exception as exc:  # keep polling; the exporter's poll timestamp shows the gap
                logger.warning(f"Field gateway poll failed: {exc}")
            await asyncio.sleep(self.poll_seconds)

    async def power_cycle(self, device_id: str, action: str) -> dict[str, Any]:
        node = self.topology.get(device_id)
        if node is None or node.kind != "device":
            raise HTTPException(status_code=404, detail=f"{device_id!r} is not a real-telemetry field device")
        spec = node.type_spec
        if spec is not None and action not in spec.allowed_actions:
            raise HTTPException(status_code=409, detail=f"{action} is not allowed for device type {node.device_type}")
        relay = node.attributes.get("power_relay")
        if relay is None:
            raise HTTPException(status_code=409, detail=f"{device_id} has no power relay to cycle")
        cabinet_id = self.topology.cabinet_of(device_id)
        cabinet = self.topology.node(cabinet_id) if cabinet_id else None
        if cabinet is None:
            raise HTTPException(status_code=409, detail=f"{device_id} is not inside a cabinet")
        mqtt_node = str(cabinet.attributes.get("mqtt_node") or cabinet.id)
        command = {
            "command_id": str(uuid.uuid4()),
            "action": "power_cycle",
            "relay": int(relay),
            "duration_s": POWER_CYCLE_SECONDS,
        }
        try:
            ack = await self.bridge.publish_command(
                node.site_id, mqtt_node, command, timeout_seconds=self.command_timeout_seconds
            )
        except BridgeNotConnected as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except CommandTimeout as exc:
            raise HTTPException(status_code=504, detail=str(exc)) from exc
        if ack.get("status") != "done":
            raise HTTPException(
                status_code=502, detail=f"{mqtt_node} rejected power_cycle: {ack.get('detail') or ack.get('status')}"
            )
        return {
            "device_id": device_id,
            "action": action,
            "command_id": command["command_id"],
            "relay": command["relay"],
            "duration_s": command["duration_s"],
            "cabinet_id": cabinet.id,
            # Recovery is not known yet: the device boots for 30-60s and verification reads Prometheus.
            "recovered": None,
        }


def create_gateway_app(runtime: GatewayRuntime, *, token: str | None = None, run_loop: bool = True) -> FastAPI:
    control_token = token if token is not None else os.getenv("ITS_FIELD_GATEWAY_TOKEN", "")

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI):
        tasks = []
        if run_loop:
            if runtime.run_bridge:
                tasks.append(asyncio.create_task(runtime.bridge.run_forever()))
            tasks.append(asyncio.create_task(runtime.run_forever()))
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            for task in tasks:
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            drain = getattr(runtime.telemetry_sink, "drain", None)
            if drain is not None:
                await drain()

    app = FastAPI(title="aiops-its ITS Field Gateway", version="0.1.0", lifespan=lifespan)

    def authorize(provided: str | None) -> None:
        if control_token and (not provided or not secrets.compare_digest(provided, control_token)):
            raise HTTPException(status_code=401, detail="field gateway authentication failed")

    @app.get("/healthz")
    async def healthz() -> dict[str, Any]:
        return {"status": "ok", "component": "its-field-gateway", "mqtt_connected": runtime.bridge.connected}

    @app.get("/state")
    async def state() -> dict[str, Any]:
        snapshot = runtime.snapshot
        return {
            "snapshot": snapshot.to_dict() if snapshot is not None else None,
            "mqtt_connected": runtime.bridge.connected,
            "sites": runtime.topology.sites_by_source("real"),
            # Kept for HttpSimulatorSource compatibility.
            "collector_stalled": snapshot is None,
        }

    # Same header name as the simulator so ItsFieldClient is shared (rename together later).
    @app.post("/devices/{device_id}/actions/{action}")
    async def device_action(
        device_id: str, action: str, x_simulator_token: str | None = Header(default=None)
    ) -> dict[str, Any]:
        authorize(x_simulator_token)
        if action not in DEVICE_ACTIONS:
            raise HTTPException(status_code=404, detail=f"unsupported device action {action!r}")
        return await runtime.power_cycle(device_id, action)

    @app.get("/work-orders")
    async def list_work_orders() -> dict[str, Any]:
        return {"work_orders": list(reversed(runtime.work_orders.orders))}

    @app.post("/work-orders", status_code=201)
    async def create_work_order(
        order: WorkOrderRequest, x_simulator_token: str | None = Header(default=None)
    ) -> dict[str, Any]:
        authorize(x_simulator_token)
        node = runtime.topology.get(order.node_id)
        if node is None or node.kind == "site":
            raise HTTPException(status_code=404, detail=f"unknown field node {order.node_id!r}")
        return runtime.work_orders.add(
            {
                "status": "open",
                "site": node.site_id,
                "created_at": datetime.now(timezone.utc).isoformat(),
                **order.model_dump(),
            }
        )

    return app
