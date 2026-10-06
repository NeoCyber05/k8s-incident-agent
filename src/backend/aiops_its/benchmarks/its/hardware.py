"""Hardware driver: the live pipeline on the physical lab cabinet (site lab-vdt).

Faults are injected over MQTT (same payload and broker user as
``scripts/lab_fault.py``) or by the operator following a printed Vietnamese
instruction; MTTD starts when the operator presses Enter ("operator-marked").
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
import json
import os
from typing import Any

from aiops_its.benchmarks.its.live import LiveDriver, LiveSettings, PreconditionError, SkipCase
from aiops_its.benchmarks.its.models import BenchmarkCase, RunResult
from aiops_its.its.topology import Topology

LAB_SITE = "lab-vdt"
Publisher = Callable[[str, str], None]  # (target, fault)


def make_lab_publisher(
    *, host: str, port: int, username: str, password: str, site: str = LAB_SITE
) -> Publisher:
    import paho.mqtt.publish as publish

    def send(target: str, fault: str) -> None:
        publish.single(
            f"lab/{site}/fault",
            json.dumps({"target": target, "fault": fault}),
            qos=1,
            hostname=host,
            port=port,
            auth={"username": username, "password": password},
            client_id="lab-demo-benchmark",
        )

    return send


def lab_publisher_from_env() -> Publisher | None:
    password = os.getenv("LAB_DEMO_MQTT_PASSWORD")
    if not password:
        return None
    return make_lab_publisher(
        host=os.getenv("MQTT_HOST", "localhost"),
        port=int(os.getenv("MQTT_PORT", "1883")),
        username=os.getenv("LAB_DEMO_MQTT_USERNAME", "lab-demo"),
        password=password,
    )


class HardwareDriver(LiveDriver):
    mode = "hardware"
    accepted_sources = frozenset({"hardware"})

    def __init__(
        self,
        settings: LiveSettings,
        topology: Topology,
        *,
        publish: Publisher | None = None,
        input_fn: Callable[[str], str] = input,
        dry_run: bool = False,
        site: str = LAB_SITE,
        **kwargs: Any,
    ) -> None:
        super().__init__(settings, topology, **kwargs)
        self.publish = publish
        self.input_fn = input_fn
        self.dry_run = dry_run
        self.site = site

    def health_checks(self) -> list[tuple[str, str]]:
        s = self.settings
        return [
            ("backend", f"{s.backend_url}/health/live"),
            ("alertmanager", f"{s.alertmanager_url}/-/healthy"),
            ("field gateway", f"{s.gateway_url}/healthz"),
        ]

    async def run(self, cases: Sequence[BenchmarkCase], repeats: int = 1) -> list[RunResult]:
        if self.dry_run:
            return [self._plan(case, repeat) for repeat in range(repeats) for case in cases]
        needs_mqtt = any(case.injection is not None and case.injection.method == "mqtt" for case in cases)
        if needs_mqtt and self.publish is None:
            raise PreconditionError("MQTT lab fault publisher not configured: set LAB_DEMO_MQTT_PASSWORD")
        return await super().run(cases, repeats)

    def _plan(self, case: BenchmarkCase, repeat: int) -> RunResult:
        injection = case.injection
        roots = ", ".join(f"{root.node} ({'/'.join(sorted(root.alerts))})" for root in case.roots) or "không có"
        self.log(f"[dry-run] {case.case_id}: {case.title}")
        if injection is not None:
            self.log(f"  Tiêm lỗi ({injection.method}): {injection.instruction}")
            self.log(f"  Khôi phục: {injection.restore}")
        self.log(f"  Gốc kỳ vọng: {roots}")
        if case.remediation is not None:
            self.log(f"  Hành động kỳ vọng: {case.remediation.action} {case.remediation.target}")
        return RunResult(case=case, mode=self.mode, repeat=repeat, status="skipped", reason="dry-run")

    async def _ask_operator(self, prompt: str) -> str:
        return await asyncio.to_thread(self.input_fn, prompt)

    async def _unhealthy_lab_nodes(self) -> list[str]:
        state = await self._json("GET", f"{self.settings.backend_url}/api/v1/its/state")
        if not state.get("available", True):
            return ["(không truy vấn được Prometheus)"]
        nodes = state.get("nodes") or {}
        lab_nodes = [node.id for node in self.topology.nodes() if node.site_id == self.site and node.kind != "site"]
        return [node for node in lab_nodes if (nodes.get(node) or {}).get("health") != "online"]

    async def prepare(self, case: BenchmarkCase, sites: set[str]) -> None:
        while True:
            unhealthy = await self._unhealthy_lab_nodes()
            if not unhealthy:
                break
            answer = await self._ask_operator(
                f"Thiết bị lab chưa sẵn sàng: {', '.join(unhealthy)}. "
                "Khắc phục rồi nhấn Enter để thử lại, hoặc gõ 'skip' để bỏ qua ca: "
            )
            if answer.strip().lower() == "skip":
                raise SkipCase(f"lab chưa sẵn sàng: {', '.join(unhealthy)}")
        await self._wait_quiet(sites)

    async def inject(self, case: BenchmarkCase) -> float:
        injection = case.injection
        self.log(f"\n=== {case.title} ===")
        if injection.method == "mqtt":
            self.publish(str(injection.mqtt_target), str(injection.mqtt_fault))
            self.log(injection.instruction)
            return self.clock()
        await self._ask_operator(f"{injection.instruction} ")
        return self.clock()

    async def restore(self, case: BenchmarkCase) -> None:
        injection = case.injection
        if injection is None:
            return
        self.log(f"Khôi phục: {injection.restore}")
        if injection.method == "manual":
            await self._ask_operator(f"{injection.restore} Nhấn Enter khi đã khôi phục xong: ")
