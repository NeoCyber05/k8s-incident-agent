"""Send sampled snapshots to the API without delaying the collector poll loop.

Only one send may be in flight. Failed and overlapping samples are dropped;
Prometheus continues to provide the real-time view independently.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
import math
import time
from typing import Protocol

import httpx

from aiops_its.its.readings import FieldSnapshot
from aiops_its.platform_kernel.observability import get_logger

logger = get_logger("aiops_its.its.collector.telemetry_sink")


class TelemetrySink(Protocol):
    async def offer(self, snapshot: FieldSnapshot) -> None: ...


class HttpTelemetrySink:
    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        interval_seconds: float = 15.0,
        timeout_seconds: float = 3.0,
        transport: httpx.AsyncBaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        for name, value in (("interval_seconds", interval_seconds), ("timeout_seconds", timeout_seconds)):
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be positive and finite")
        self.url = f"{base_url.rstrip('/')}/api/v1/its/telemetry/snapshots"
        self.token = token
        self.interval_seconds = interval_seconds
        self.timeout_seconds = timeout_seconds
        self.transport = transport
        self.clock = clock
        self._last_sent: float | None = None
        self._task: asyncio.Task[None] | None = None

    async def offer(self, snapshot: FieldSnapshot) -> None:
        now = self.clock()
        if self._last_sent is not None and now - self._last_sent < self.interval_seconds:
            return
        if self._task is not None and not self._task.done():
            return
        self._last_sent = now
        self._task = asyncio.create_task(self._send(snapshot))

    async def drain(self) -> None:
        """Wait for the current send during shutdown, bounded by its timeout."""
        if self._task is not None:
            await self._task

    async def _send(self, snapshot: FieldSnapshot) -> None:
        try:
            await asyncio.wait_for(self._post(snapshot), timeout=self.timeout_seconds)
        except Exception as exc:
            # Bodies, URLs and exception messages may contain field secrets.
            logger.warning("ITS telemetry ingest failed, sample dropped (%s)", type(exc).__name__)

    async def _post(self, snapshot: FieldSnapshot) -> None:
        async with httpx.AsyncClient(timeout=self.timeout_seconds, transport=self.transport) as client:
            response = await client.post(
                self.url,
                json={"snapshot": snapshot.to_dict()},
                headers={"Authorization": f"Bearer {self.token}"},
            )
            response.raise_for_status()


def telemetry_sink_from_env(env: Mapping[str, str]) -> HttpTelemetrySink | None:
    url = env.get("ITS_TELEMETRY_INGEST_URL", "").strip()
    token = env.get("ITS_TELEMETRY_INGEST_TOKEN", "").strip()
    if not url or not token:
        return None
    return HttpTelemetrySink(
        url, token, interval_seconds=float(env.get("ITS_TELEMETRY_INTERVAL_SECONDS", "15"))
    )
