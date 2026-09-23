"""Source-routed telemetry adapter factory for Prometheus, Loki, and Traces."""

from __future__ import annotations

from dataclasses import dataclass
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


@dataclass(frozen=True)
class TraceQueryResult:
    traces: tuple[dict[str, Any], ...] = ()
    unavailable_reason: str | None = None


class TargetTelemetryClient:
    """Client for executing namespace/target-bounded telemetry queries."""

    def __init__(
        self,
        source: TelemetrySource,
        timeout_seconds: float = 10.0,
        *,
        namespace: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.source = source
        self.namespace = namespace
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
        result = await self.query_traces_result(
            service=service,
            operation=operation,
            start=start,
            end=end,
            limit=limit,
        )
        return list(result.traces)

    async def query_traces_result(
        self,
        service: str,
        operation: str | None = None,
        start: str | None = None,
        end: str | None = None,
        limit: int = 20,
    ) -> TraceQueryResult:
        call = TelemetryClientCall(
            source_id=self.source.source_id,
            query=f"service={service}",
            labels={"service": service},
            start=start,
            end=end,
        )
        self.calls.append(call)
        endpoints = getattr(self.source, "trace_endpoints", {})
        endpoint = endpoints.get(self.namespace) if self.namespace is not None else None
        if endpoint is None:
            return TraceQueryResult(unavailable_reason="trace_endpoint_not_configured")
        if getattr(endpoint, "backend", None) != "jaeger":
            return TraceQueryResult(unavailable_reason="trace_backend_unsupported")

        params: dict[str, Any] = {
            "service": service,
            "limit": min(max(limit, 1), 100),
        }
        if operation:
            params["operation"] = operation
        if start:
            params["start"] = start
        if end:
            params["end"] = end

        try:
            async with httpx.AsyncClient(timeout=self.timeout, transport=self.transport) as client:
                response = await client.get(
                    f"{str(endpoint.url).rstrip('/')}/api/traces",
                    params=params,
                )
                if response.status_code != 200:
                    return TraceQueryResult(
                        unavailable_reason=f"trace_http_status_{response.status_code}"
                    )
                try:
                    payload = response.json()
                except (ValueError, TypeError):
                    return TraceQueryResult(unavailable_reason="trace_invalid_json")
                data = payload.get("data") if isinstance(payload, dict) else None
                if not isinstance(data, list) or not all(isinstance(item, dict) for item in data):
                    return TraceQueryResult(unavailable_reason="trace_malformed_payload")
                return TraceQueryResult(traces=tuple(data[: params["limit"]]))
        except httpx.TimeoutException:
            return TraceQueryResult(unavailable_reason="trace_timeout")
        except httpx.HTTPError:
            return TraceQueryResult(unavailable_reason="trace_request_failed")


class TelemetryAdapterFactory:
    """Factory that creates and caches target-bounded telemetry clients."""

    def __init__(self, catalog: TelemetrySourceCatalog | None = None) -> None:
        self._catalog = catalog
        self._cache: dict[tuple[str, str | None], TargetTelemetryClient] = {}

    @property
    def catalog(self) -> TelemetrySourceCatalog:
        if self._catalog is None:
            self._catalog = TelemetrySourceCatalog.from_file(default_telemetry_sources_path())
        return self._catalog

    def get_client(self, source_id: str, namespace: str | None = None) -> TargetTelemetryClient:
        key = (source_id, namespace)
        if key not in self._cache:
            source = self.catalog.get(source_id)
            self._cache[key] = TargetTelemetryClient(source, namespace=namespace)
        return self._cache[key]
