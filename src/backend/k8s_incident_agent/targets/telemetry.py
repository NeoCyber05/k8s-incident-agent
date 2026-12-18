"""Source-routed telemetry adapter factory for Prometheus, Loki, and Traces."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import asyncio
from typing import Any

import httpx

from k8s_incident_agent.lab.application_catalog import (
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
        from k8s_incident_agent.telemetry.tempo import TempoClient
        from k8s_incident_agent.rca.service_registry import load_configured_service_registry

        app = load_configured_service_registry().applications.get(endpoint.application_id)
        aliases = next((s.aliases for s in app.services if s.matches(service)), ()) if app else ()

        def timestamp(value, default):
            if value is None:
                return default
            try:
                number = float(value)
            except ValueError:
                result = datetime.fromisoformat(value.replace("Z", "+00:00"))
                if result.tzinfo is None:
                    raise ValueError("trace_invalid_time_range")
                return result
            return datetime.fromtimestamp(number, timezone.utc)

        try:
            end_at = timestamp(end, datetime.now(timezone.utc))
            start_at = timestamp(start, end_at - timedelta(minutes=15))
            if start_at >= end_at:
                raise ValueError("trace_invalid_time_range")
            traces = await asyncio.wait_for(
                TempoClient(str(endpoint.url), transport=self.transport, timeout_seconds=self.timeout.read).search(
                    service, start_at, end_at, operation=operation, limit=limit,
                    namespace=self.namespace, application_id=endpoint.application_id,
                    environment=endpoint.environment,
                    service_aliases=aliases,
                ), timeout=self.timeout.read,
            )
            return TraceQueryResult(traces=traces)
        except (asyncio.TimeoutError, httpx.TimeoutException):
            reason = "trace_timeout"
        except httpx.HTTPStatusError as exc:
            reason = f"trace_http_status_{exc.response.status_code}"
        except httpx.HTTPError:
            reason = "trace_request_failed"
        except (ValueError, OverflowError, OSError) as exc:
            reason = str(exc) if str(exc).startswith("trace_") else "trace_invalid_time_range"
        return TraceQueryResult(unavailable_reason=reason)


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
