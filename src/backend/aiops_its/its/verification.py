"""Closed-loop verification for ITS field actions.

A PoE reset or reboot is only "done" when telemetry shows the device healthy
again. The verifier polls the same live Prometheus state the map uses and
requires several consecutive ``online`` samples, so a single stale scrape
cannot mark a still-broken device as fixed.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Any

from aiops_its.actions.domain import ActionRequest
from aiops_its.actions.executors.base import ExecutorResult
from aiops_its.actions.worker import VerificationResult
from aiops_its.its.live import LiveFieldState, query_live_state
from aiops_its.platform_kernel.observability import get_logger

logger = get_logger("aiops_its.its.verification")

RECOVERED_HEALTH = "online"
LiveQuery = Callable[..., Awaitable[LiveFieldState]]


class ItsRecoveryVerifier:
    def __init__(
        self,
        prometheus_url: str,
        *,
        topology: Any | None = None,
        live_query: LiveQuery = query_live_state,
        timeout_seconds: float = 45.0,
        interval_seconds: float = 5.0,
        required_consecutive: int = 2,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.prometheus_url = prometheus_url
        self._topology = topology
        self.live_query = live_query
        self.timeout_seconds = timeout_seconds
        self.interval_seconds = interval_seconds
        self.required_consecutive = required_consecutive
        self.sleep = sleep
        self.clock = clock

    @property
    def topology(self) -> Any:
        if self._topology is not None:
            return self._topology
        from aiops_its.its.topology import load_configured_topology

        return load_configured_topology()

    async def verify(self, request: ActionRequest, result: ExecutorResult) -> VerificationResult:
        device_id = str(request.arguments.get("device_id") or "")
        if (result.output or {}).get("recovered") is False:
            return VerificationResult(
                conclusive=True,
                succeeded=False,
                evidence=[f"{device_id}: thiết bị báo recovered=false sau thao tác"],
            )
        topology = self.topology
        node = topology.get(device_id)
        if node is None:
            return VerificationResult(conclusive=False, succeeded=False, evidence=[])

        deadline = self.clock() + self.timeout_seconds
        streak, observed, last, reasons = 0, False, "unknown", []
        last_measurement_id: str | None = None
        while True:
            try:
                live = await self.live_query(self.prometheus_url, site_id=node.site_id)
                observed = True
                last, reasons = live.health(topology, device_id)
                measurement_id = live.measurement_id(device_id)
                # A repeated read of the *same underlying measurement*
                # (identical raw collector timestamp) is not a second,
                # independent confirmation of recovery -- it is the same
                # stale scrape queried twice. Only advance the streak when
                # either the measurement genuinely changed, or we have no
                # measurement-identity information at all (legacy
                # fixtures/backends without it keep their prior behavior).
                if last == RECOVERED_HEALTH and measurement_id is not None and measurement_id == last_measurement_id:
                    pass
                else:
                    streak = streak + 1 if last == RECOVERED_HEALTH else 0
                if measurement_id is not None:
                    last_measurement_id = measurement_id
                if streak >= self.required_consecutive:
                    return VerificationResult(
                        conclusive=True,
                        succeeded=True,
                        evidence=[
                            f"{device_id}: health={last} trong {streak} lần đo liên tiếp",
                            live.describe(topology, device_id),
                        ],
                    )
            except Exception as exc:
                logger.warning(f"verification query failed for {device_id}: {exc}")
            if self.clock() >= deadline:
                break
            await self.sleep(self.interval_seconds)

        if not observed:
            return VerificationResult(
                conclusive=False,
                succeeded=False,
                evidence=[f"{device_id}: không truy vấn được Prometheus khi kiểm chứng"],
            )
        detail = "; ".join(reasons) or last
        return VerificationResult(
            conclusive=True,
            succeeded=False,
            evidence=[f"{device_id}: vẫn {last} sau {self.timeout_seconds:.0f}s ({detail})"],
        )
