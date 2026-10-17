"""REST control plane for the ITS simulator plus the embedded collector loop.

Control API (default :9106) drives scenarios and remediation actions and
stands in for the maintenance system's work-order endpoint; the collector
exposes Prometheus metrics (default :9105) from the simulator via the same
``DeviceSource`` contract a real field adapter would implement.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import secrets
from datetime import datetime, timezone
from typing import Any, Literal

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from aiops_its.its.collector.events import EventEmitter
from aiops_its.its.collector.exporter import FieldMetricsCollector
from aiops_its.its.collector.sources import DeviceSource, SimulatorSource
from aiops_its.its.collector.telemetry_sink import TelemetrySink
from aiops_its.its.simulator.engine import FieldSimulator, SimulatorError
from aiops_its.its.inventory.sync import InventorySync
from aiops_its.its.simulator.scenarios import Scenario, ScenarioRunner
from aiops_its.its.simulator.control import SimulatorControl, SimulatorControlError

DEVICE_ACTIONS = {"reset_poe_port": "reset_poe_port", "reboot_device": "reboot_device"}
MAX_WORK_ORDERS = 500


class WorkOrderRequest(BaseModel):
    node_id: str = Field(min_length=1, max_length=64)
    category: Literal["power", "cooling", "network", "device_hardware", "optics", "other"]
    priority: Literal["P1", "P2", "P3"]
    summary: str = Field(min_length=1, max_length=512)


class SessionStartRequest(BaseModel):
    scenario_name: str = Field(min_length=1)
    target_id: str | None = None
    ttl_seconds: int = Field(default=900, gt=0, le=86400)


class SessionGenerationRequest(BaseModel):
    generation: str = Field(min_length=1)


class SessionRenewRequest(BaseModel):
    generation: str = Field(min_length=1)
    ttl_seconds: int = Field(default=900, gt=0, le=86400)


_CONTROL_ERROR_STATUS: dict[str, int] = {
    "SIMULATOR_BUSY": 409,
    "SIMULATOR_UNKNOWN_SCENARIO": 404,
    "SIMULATOR_UNKNOWN_TARGET": 404,
    "SIMULATOR_TARGET_UNAVAILABLE": 409,
    "SIMULATOR_START_FAILED": 409,
    "SIMULATOR_SESSION_NOT_FOUND": 404,
    "SIMULATOR_STALE_GENERATION": 409,
    "SIMULATOR_NOT_RECOVERABLE": 409,
    "SIMULATOR_RECOVERY_FAILED": 409,
}


def _raise_control_http(exc: SimulatorControlError) -> None:
    status_code = _CONTROL_ERROR_STATUS.get(exc.code, 409)
    raise HTTPException(status_code=status_code, detail={"code": exc.code, "message": str(exc)}) from exc


class SimulatorRuntime:
    """Owns simulated time, scenario steps and the collector poll."""

    def __init__(
        self,
        simulator: FieldSimulator,
        runner: ScenarioRunner,
        metrics: FieldMetricsCollector,
        *,
        source: DeviceSource | None = None,
        emitter: EventEmitter | None = None,
        tick_seconds: float = 1.0,
        inventory: InventorySync | None = None,
        inventory_interval_seconds: float = 10.0,
        telemetry_sink: TelemetrySink | None = None,
    ) -> None:
        self.simulator = simulator
        self.runner = runner
        self.metrics = metrics
        self.source = source or SimulatorSource(simulator)
        self.emitter = emitter or EventEmitter()
        self.tick_seconds = tick_seconds
        self.inventory = inventory
        self.inventory_interval_seconds = inventory_interval_seconds
        self.telemetry_sink = telemetry_sink
        self._since_inventory_check = 0.0
        self.lock = asyncio.Lock()
        self.work_orders: list[dict[str, Any]] = []
        self.work_order_seq = 0

    async def step(self, real_seconds: float) -> None:
        await self._sync_inventory(real_seconds)
        async with self.lock:
            self.simulator.advance(real_seconds)
            self.runner.tick()
        snapshot = await self.source.poll()
        if snapshot is not None:
            self.metrics.update(snapshot)
            self.emitter.observe(snapshot)
            if self.telemetry_sink is not None:
                await self.telemetry_sink.offer(snapshot)

    async def _sync_inventory(self, real_seconds: float) -> None:
        if self.inventory is None:
            return
        self._since_inventory_check += real_seconds
        if self._since_inventory_check < self.inventory_interval_seconds:
            return
        self._since_inventory_check = 0.0
        topology = await self.inventory.fetch()
        if topology is None:
            return
        async with self.lock:
            self.simulator.set_topology(topology)
        self.metrics.topology = topology

    async def run_forever(self) -> None:
        loop = asyncio.get_running_loop()
        last = loop.time()
        while True:
            await asyncio.sleep(self.tick_seconds)
            now = loop.time()
            await self.step(now - last)
            last = now


def _scenario_view(scenario: Scenario) -> dict[str, Any]:
    return {
        "name": scenario.name,
        "title": scenario.title,
        "seed": scenario.seed,
        "expect": dict(scenario.expect),
        "steps": [
            {"at": step.at, "action": step.action, "target": step.target, "params": dict(step.params)}
            for step in scenario.steps
        ],
    }


def create_simulator_app(
    runtime: SimulatorRuntime,
    *,
    token: str | None = None,
    run_loop: bool = True,
    control: SimulatorControl | None = None,
) -> FastAPI:
    control_token = token if token is not None else os.getenv("ITS_SIMULATOR_TOKEN", "")

    def reject_if_owned() -> None:
        """Legacy calls work when unowned; an owned session blocks them with 409."""
        if control is not None and control.is_owned():
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "SIMULATOR_SESSION_OWNED",
                    "message": f"simulator is owned by run {control.owner_run_id!r}; use /sessions",
                },
            )

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI):
        task = asyncio.create_task(runtime.run_forever()) if run_loop else None
        await runtime.step(0)
        try:
            yield
        finally:
            if task is not None:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            drain = getattr(runtime.telemetry_sink, "drain", None)
            if drain is not None:
                await drain()

    app = FastAPI(title="aiops-its ITS Simulator", version="0.1.0", lifespan=lifespan)

    def authorize(provided: str | None) -> None:
        # Mutating endpoints are token-guarded when a token is configured.
        if control_token and (not provided or not secrets.compare_digest(provided, control_token)):
            raise HTTPException(status_code=401, detail="simulator control authentication failed")

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok", "component": "its-simulator"}

    @app.get("/state")
    async def state() -> dict[str, Any]:
        async with runtime.lock:
            snapshot = runtime.simulator.snapshot()
            return {
                "snapshot": snapshot.to_dict(),
                "faults": runtime.simulator.fault_summary(),
                "active_scenarios": [item[0].name for item in runtime.runner.active],
                "history": runtime.runner.history[-50:],
                "collector_stalled": runtime.simulator.state.collector_stalled,
            }

    @app.get("/scenarios")
    async def list_scenarios() -> dict[str, Any]:
        return {"scenarios": [_scenario_view(item) for item in runtime.runner.catalog.values()]}

    @app.post("/scenarios/{name}/start", status_code=202)
    async def start_scenario(name: str, x_simulator_token: str | None = Header(default=None)) -> dict[str, Any]:
        authorize(x_simulator_token)
        reject_if_owned()
        async with runtime.lock:
            try:
                scenario = runtime.runner.start(name)
            except SimulatorError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"started": _scenario_view(scenario)}

    @app.post("/recover", status_code=202)
    async def recover(x_simulator_token: str | None = Header(default=None)) -> dict[str, Any]:
        authorize(x_simulator_token)
        reject_if_owned()
        async with runtime.lock:
            runtime.runner.recover()
        return {"recovered": True}

    @app.post("/devices/{device_id}/actions/{action}")
    async def device_action(
        device_id: str,
        action: str,
        x_simulator_token: str | None = Header(default=None),
    ) -> dict[str, Any]:
        authorize(x_simulator_token)
        reject_if_owned()
        method = DEVICE_ACTIONS.get(action)
        if method is None:
            raise HTTPException(status_code=404, detail=f"unsupported device action {action!r}")
        async with runtime.lock:
            try:
                return getattr(runtime.simulator, method)(device_id)
            except SimulatorError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/work-orders")
    async def list_work_orders() -> dict[str, Any]:
        return {"work_orders": list(reversed(runtime.work_orders))}

    @app.post("/work-orders", status_code=201)
    async def create_work_order(
        order: WorkOrderRequest, x_simulator_token: str | None = Header(default=None)
    ) -> dict[str, Any]:
        authorize(x_simulator_token)
        node = runtime.simulator.topology.get(order.node_id)
        if node is None or node.kind == "site":
            raise HTTPException(status_code=404, detail=f"unknown field node {order.node_id!r}")
        async with runtime.lock:
            runtime.work_order_seq += 1
            stored = {
                "work_order_id": f"WO-{runtime.work_order_seq:05d}",
                "status": "open",
                "site": node.site_id,
                "created_at": datetime.now(timezone.utc).isoformat(),
                **order.model_dump(),
            }
            runtime.work_orders = [*runtime.work_orders, stored][-MAX_WORK_ORDERS:]
        return stored

    @app.get("/session-owner")
    async def session_owner(x_simulator_token: str | None = Header(default=None)) -> dict[str, Any] | None:
        authorize(x_simulator_token)
        if control is None:
            raise HTTPException(status_code=404, detail="simulator session control is not configured")
        receipt = await control.owner()
        return receipt.model_dump(mode="json") if receipt is not None else None

    @app.post("/sessions/{run_id}/start")
    async def session_start(
        run_id: str, body: SessionStartRequest, x_simulator_token: str | None = Header(default=None)
    ) -> dict[str, Any]:
        authorize(x_simulator_token)
        if control is None:
            raise HTTPException(status_code=404, detail="simulator session control is not configured")
        try:
            receipt = await control.start(run_id, body.scenario_name, body.target_id, body.ttl_seconds)
        except SimulatorControlError as exc:
            _raise_control_http(exc)
        return receipt.model_dump(mode="json")

    @app.get("/sessions/{run_id}")
    async def session_status(run_id: str, x_simulator_token: str | None = Header(default=None)) -> dict[str, Any]:
        authorize(x_simulator_token)
        if control is None:
            raise HTTPException(status_code=404, detail="simulator session control is not configured")
        try:
            receipt = await control.status(run_id)
        except SimulatorControlError as exc:
            _raise_control_http(exc)
        return receipt.model_dump(mode="json")

    @app.post("/sessions/{run_id}/recover")
    async def session_recover(
        run_id: str, body: SessionGenerationRequest, x_simulator_token: str | None = Header(default=None)
    ) -> dict[str, Any]:
        authorize(x_simulator_token)
        if control is None:
            raise HTTPException(status_code=404, detail="simulator session control is not configured")
        try:
            receipt = await control.recover(run_id, body.generation)
        except SimulatorControlError as exc:
            _raise_control_http(exc)
        return receipt.model_dump(mode="json")

    @app.post("/sessions/{run_id}/renew")
    async def session_renew(
        run_id: str, body: SessionRenewRequest, x_simulator_token: str | None = Header(default=None)
    ) -> dict[str, Any]:
        authorize(x_simulator_token)
        if control is None:
            raise HTTPException(status_code=404, detail="simulator session control is not configured")
        try:
            receipt = await control.renew(run_id, body.generation, body.ttl_seconds)
        except SimulatorControlError as exc:
            _raise_control_http(exc)
        return receipt.model_dump(mode="json")

    @app.post("/sessions/{run_id}/release", status_code=204)
    async def session_release(
        run_id: str, body: SessionGenerationRequest, x_simulator_token: str | None = Header(default=None)
    ) -> None:
        authorize(x_simulator_token)
        if control is None:
            raise HTTPException(status_code=404, detail="simulator session control is not configured")
        try:
            await control.release(run_id, body.generation)
        except SimulatorControlError as exc:
            _raise_control_http(exc)
        return None

    return app
