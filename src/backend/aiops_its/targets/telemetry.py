"""Source-routed telemetry adapter factory for Prometheus, Loki, and Traces."""

from __future__ import annotations

from typing import Any
import httpx

from aiops_its.lab.application_catalog import (
    TelemetrySource,
    TelemetrySourceCatalog,
    default_telemetry_sources_path,
)


class TelemetryClientCall:
    """Recorded query call for inspection and testing."""

    def __init__(
        self,
        source_id: str,
        query: str,
        labels: dict[str, str],
        start: str | None = None,
        end: str | None = None,
    ) -> None:
        self.source_id = source_id
        self.query = query
        self.labels = labels
        self.start = start
        self.end = end


class TargetTelemetryClient:
    """Client for executing namespace/target-bounded telemetry queries."""

    def __init__(
        self,
        source: TelemetrySource,
        timeout_seconds: float = 10.0,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.source = source
        self.timeout = httpx.Timeout(timeout_seconds)
        self.transport = transport
        self.calls: list[TelemetryClientCall] = []

    async def query_metric(
        self,
        query: str,
        labels: dict[str, str],
        start: str | None = None,
        end: str | None = None,
        step: int = 15,
    ) -> list[dict[str, Any]]:
        call = TelemetryClientCall(
            source_id=self.source.source_id,
            query=query,
            labels=labels,
            start=start,
            end=end,
        )
        self.calls.append(call)
        prom_url = str(self.source.prometheus_url).rstrip("/")
        try:
            async with httpx.AsyncClient(timeout=self.timeout, transport=self.transport) as client:
                if start and end:
                    res = await client.get(
                        f"{prom_url}/api/v1/query_range",
                        params={"query": query, "start": start, "end": end, "step": step},
                    )
                else:
                    res = await client.get(f"{prom_url}/api/v1/query", params={"query": query})
                if res.status_code == 200:
                    payload = res.json()
                    return payload.get("data", {}).get("result", [])
        except Exception:
            pass
        return []

    async def query_logs(
        self,
        logql: str,
        labels: dict[str, str],
        start: str | None = None,
        end: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        call = TelemetryClientCall(
            source_id=self.source.source_id,
            query=logql,
            labels=labels,
            start=start,
            end=end,
        )
        self.calls.append(call)
        loki_url = str(self.source.loki_url).rstrip("/")
        try:
            async with httpx.AsyncClient(timeout=self.timeout, transport=self.transport) as client:
                params: dict[str, Any] = {"query": logql, "limit": limit}
                if start:
                    params["start"] = start
                if end:
                    params["end"] = end
                res = await client.get(f"{loki_url}/loki/api/v1/query_range", params=params)
                if res.status_code == 200:
                    payload = res.json()
                    return payload.get("data", {}).get("result", [])
        except Exception:
            pass
        return []

    async def query_traces(
        self,
        service: str,
        operation: str | None = None,
        start: str | None = None,
        end: str | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        call = TelemetryClientCall(
            source_id=self.source.source_id,
            query=f"service={service}",
            labels={"service": service},
            start=start,
            end=end,
        )
        self.calls.append(call)
        return []


class TelemetryAdapterFactory:
    """Factory that creates and caches target-bounded telemetry clients."""

    def __init__(self, catalog: TelemetrySourceCatalog | None = None) -> None:
        self._catalog = catalog
        self._cache: dict[str, TargetTelemetryClient] = {}

    @property
    def catalog(self) -> TelemetrySourceCatalog:
        if self._catalog is None:
            self._catalog = TelemetrySourceCatalog.from_file(default_telemetry_sources_path())
        return self._catalog

    def get_client(self, source_id: str) -> TargetTelemetryClient:
        if source_id not in self._cache:
            source = self.catalog.get(source_id)
            self._cache[source_id] = TargetTelemetryClient(source)
        return self._cache[source_id]
