"""Prometheus access bound to catalogue-owned telemetry sources."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import httpx

if TYPE_CHECKING:
    from k8s_incident_agent.lab.application_catalog import TelemetrySourceCatalog


class PrometheusQueryError(RuntimeError):
    """A named Prometheus source was reachable but rejected a query."""


@dataclass(frozen=True)
class PrometheusClient:
    source_id: str
    base_url: str
    timeout_seconds: float = 5.0

    async def query(self, expression: str) -> list[dict[str, Any]]:
        payload = await self._request("/api/v1/query", {"query": expression})
        return payload.get("data", {}).get("result", [])

    async def query_range(
        self,
        expression: str,
        start: float,
        end: float,
        step: str = "15s",
    ) -> list[dict[str, Any]]:
        payload = await self._request(
            "/api/v1/query_range",
            {
                "query": expression,
                "start": str(int(start)),
                "end": str(int(end)),
                "step": step,
            },
        )
        return payload.get("data", {}).get("result", [])

    async def targets(self) -> list[dict[str, Any]]:
        payload = await self._request("/api/v1/targets", {})
        return payload.get("data", {}).get("activeTargets", [])

    async def _request(self, path: str, params: dict[str, str]) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                response = await client.get(f"{self.base_url}{path}", params=params)
                response.raise_for_status()
        except httpx.HTTPError as exc:
            raise PrometheusQueryError(
                f"Prometheus source {self.source_id!r} query failed: {exc}"
            ) from exc
        payload = response.json()
        if payload.get("status") != "success":
            raise PrometheusQueryError(
                f"Prometheus source {self.source_id!r} returned a non-success response"
            )
        return payload


class PrometheusClientFactory:
    def __init__(self, source_catalog: TelemetrySourceCatalog) -> None:
        self.source_catalog = source_catalog

    def client(self, source_id: str) -> PrometheusClient:
        source = self.source_catalog.get(source_id)
        return PrometheusClient(
            source_id=source.source_id,
            base_url=str(source.url).rstrip("/"),
        )
