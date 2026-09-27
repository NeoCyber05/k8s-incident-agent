"""REST control plane for the ITS simulator plus the embedded collector loop.

Control API (default :9106) drives scenarios and remediation actions; the
collector exposes Prometheus metrics (default :9105) from the simulator via
the same ``DeviceSource`` contract a real field adapter would implement.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import secrets
from typing import Any

from fastapi import FastAPI, Header, HTTPException

from aiops_its.its.collector.events import EventEmitter
from aiops_its.its.collector.exporter import FieldMetricsCollector
from aiops_its.its.collector.sources import DeviceSource, SimulatorSource
from aiops_its.its.simulator.engine import FieldSimulator, SimulatorError
from aiops_its.its.simulator.scenarios import Scenario, ScenarioRunner

DEVICE_ACTIONS = {"reset_poe_port": "reset_poe_port", "reboot_device": "reboot_device"}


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
    ) -> None:
        self.simulator = simulator
        self.runner = runner
        self.metrics = metrics
        self.source = source or SimulatorSource(simulator)
        self.emitter = emitter or EventEmitter()
        self.tick_seconds = tick_seconds
        self.lock = asyncio.Lock()

    async def step(self, real_seconds: float) -> None:
        async with self.lock:
            self.simulator.advance(real_seconds)
            self.runner.tick()
        snapshot = await self.source.poll()
        if snapshot is not None:
            self.metrics.update(snapshot)
            self.emitter.observe(snapshot)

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


def create_simulator_app(runtime: SimulatorRuntime, *, token: str | None = None, run_loop: bool = True) -> FastAPI:
    control_token = token if token is not None else os.getenv("ITS_SIMULATOR_TOKEN", "")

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
        async with runtime.lock:
            try:
                scenario = runtime.runner.start(name)
            except SimulatorError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"started": _scenario_view(scenario)}

    @app.post("/recover", status_code=202)
    async def recover(x_simulator_token: str | None = Header(default=None)) -> dict[str, Any]:
        authorize(x_simulator_token)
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
        method = DEVICE_ACTIONS.get(action)
        if method is None:
            raise HTTPException(status_code=404, detail=f"unsupported device action {action!r}")
        async with runtime.lock:
            try:
                return getattr(runtime.simulator, method)(device_id)
            except SimulatorError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc

    return app
