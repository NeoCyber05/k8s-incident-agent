"""Keeps a field process (simulator, field gateway) in step with the API inventory.

Polls ``GET /api/v1/its/inventory/snapshot?since=<revision>``: 304 means
unchanged; 200 carries the full document. Any failure keeps the current
topology, so the process never stops because the API is down.
"""

from __future__ import annotations

from typing import Any

import httpx

from aiops_its.its.topology import Topology, parse_topology
from aiops_its.platform_kernel.observability import get_logger

logger = get_logger("aiops_its.its.inventory.sync")


class InventorySync:
    def __init__(
        self,
        base_url: str,
        *,
        timeout_seconds: float = 3.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.transport = transport
        self.revision: int | None = None

    async def fetch(self) -> Topology | None:
        """The new topology when the inventory changed since the last fetch, else ``None``."""
        params = {} if self.revision is None else {"since": self.revision}
        kwargs: dict[str, Any] = {"timeout": self.timeout_seconds}
        if self.transport is not None:
            kwargs["transport"] = self.transport
        try:
            async with httpx.AsyncClient(**kwargs) as client:
                response = await client.get(f"{self.base_url}/api/v1/its/inventory/snapshot", params=params)
            if response.status_code == 304:
                return None
            response.raise_for_status()
            body = response.json()
            topology = parse_topology(body["document"])
            revision = int(body["revision"])
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            logger.warning(f"ITS inventory sync failed, keeping current topology: {exc}")
            return None
        self.revision = revision
        return topology
