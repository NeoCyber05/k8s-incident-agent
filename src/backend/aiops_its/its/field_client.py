"""HTTP client for field-device control (the simulator locally; a device
management gateway in production exposes the same two operations)."""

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
        timeout_seconds: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = (base_url or settings.ITS_SIMULATOR_URL).rstrip("/")
        self.token = token
        self.timeout_seconds = timeout_seconds
        self.transport = transport

    async def device_action(self, device_id: str, action: str) -> dict[str, Any]:
        if action not in FIELD_ACTIONS:
            raise ValueError(f"unsupported field action {action!r}")
        headers = {"X-Simulator-Token": self.token} if self.token else {}
        kwargs: dict[str, Any] = {"timeout": self.timeout_seconds}
        if self.transport is not None:
            kwargs["transport"] = self.transport
        async with httpx.AsyncClient(**kwargs) as client:
            response = await client.post(
                f"{self.base_url}/devices/{device_id}/actions/{action}", headers=headers
            )
            response.raise_for_status()
            return response.json()
