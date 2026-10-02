"""HTTP client for field operations.

Two backends expose the same API: the simulator (simulated sites) and the
field gateway (sites with ``telemetry_source: real``). Each call is routed by
the telemetry source of the target node's site.
"""

from __future__ import annotations

from typing import Any

import httpx

from aiops_its.platform_kernel.config import settings

FIELD_ACTIONS = frozenset({"reset_poe_port", "reboot_device"})


class ItsFieldClient:
    def __init__(
        self,
        base_url: str | None = None,
        *,
        token: str | None = None,
        gateway_url: str | None = None,
        gateway_token: str | None = None,
        timeout_seconds: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = (base_url or settings.ITS_SIMULATOR_URL).rstrip("/")
        self.token = token
        self.gateway_url = (gateway_url or settings.ITS_FIELD_GATEWAY_URL).rstrip("/")
        self.gateway_token = gateway_token
        self.timeout_seconds = timeout_seconds
        self.transport = transport

    async def device_action(self, device_id: str, action: str, *, site_source: str = "simulator") -> dict[str, Any]:
        if action not in FIELD_ACTIONS:
            raise ValueError(f"unsupported field action {action!r}")
        return await self._post(f"/devices/{device_id}/actions/{action}", site_source=site_source)

    async def create_work_order(
        self, node_id: str, *, category: str, priority: str, summary: str, site_source: str = "simulator"
    ) -> dict[str, Any]:
        """Open a maintenance work order for a field crew; returns the stored order."""
        return await self._post(
            "/work-orders",
            json={"node_id": node_id, "category": category, "priority": priority, "summary": summary},
            site_source=site_source,
        )

    async def _post(
        self, path: str, *, json: dict[str, Any] | None = None, site_source: str = "simulator"
    ) -> dict[str, Any]:
        real = site_source == "real"
        base_url = self.gateway_url if real else self.base_url
        token = self.gateway_token if real else self.token
        # The gateway reuses the simulator's header so both share one client.
        headers = {"X-Simulator-Token": token} if token else {}
        kwargs: dict[str, Any] = {"timeout": self.timeout_seconds}
        if self.transport is not None:
            kwargs["transport"] = self.transport
        async with httpx.AsyncClient(**kwargs) as client:
            response = await client.post(f"{base_url}{path}", headers=headers, json=json)
            response.raise_for_status()
            return response.json()
