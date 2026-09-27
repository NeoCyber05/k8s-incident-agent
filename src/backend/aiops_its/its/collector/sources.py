"""Device sources the collector can poll.

Only ``SimulatorSource`` / ``HttpSimulatorSource`` exist today. Real adapters
(MQTT subscriber, RTSP probe via ffprobe, SNMP for cabinets) implement the
same protocol so the exporter, alert rules and backend stay unchanged.
"""

from __future__ import annotations

from typing import Protocol

import httpx

from aiops_its.its.readings import FieldSnapshot


class DeviceSource(Protocol):
    name: str

    async def poll(self) -> FieldSnapshot | None:
        """Return the latest snapshot, or None when no fresh data is available."""
        ...


class SimulatorSource:
    """In-process source reading the simulator's observable state."""

    name = "simulator"

    def __init__(self, simulator) -> None:
        self.simulator = simulator

    async def poll(self) -> FieldSnapshot | None:
        if self.simulator.state.collector_stalled:
            return None
        return self.simulator.snapshot()


class HttpSimulatorSource:
    """Source for a simulator running as a separate process."""

    name = "simulator-http"

    def __init__(self, base_url: str, *, timeout_seconds: float = 3.0, transport=None) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.transport = transport

    async def poll(self) -> FieldSnapshot | None:
        kwargs = {"timeout": self.timeout_seconds}
        if self.transport is not None:
            kwargs["transport"] = self.transport
        async with httpx.AsyncClient(**kwargs) as client:
            response = await client.get(f"{self.base_url}/state")
            response.raise_for_status()
            body = response.json()
        if body.get("collector_stalled"):
            return None
        return FieldSnapshot.from_dict(body["snapshot"])
