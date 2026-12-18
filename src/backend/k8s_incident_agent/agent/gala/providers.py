"""Adapters and parsers for external GALA+ telemetry providers."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol, runtime_checkable

from .identity import CanonicalIdentityResolver
from .models import EdgeObservation, IncidentScope, TraceSpan


def parse_tempo_traces(payload: Any, resolver: CanonicalIdentityResolver) -> tuple[TraceSpan, ...]:
    from k8s_incident_agent.telemetry.tempo import parse_otlp_trace

    if not isinstance(payload, Mapping):
        return ()
    trace_id = payload.get("traceID")
    if not isinstance(trace_id, str):
        return ()
    spans = []
    for span in parse_otlp_trace(payload, trace_id):
        if (span.application_id, span.environment, span.namespace) != (
            resolver.target_id, resolver.environment, resolver.namespace,
        ):
            continue
        resolution = resolver.resolve(span.service)
        if resolution.service is not None:
            spans.append(TraceSpan(
                trace_id=span.trace_id, span_id=span.span_id, parent_span_id=span.parent_span_id,
                service=resolution.service, operation=span.name, started_at=span.started_at,
                duration_ms=span.duration_ms, error=span.error,
                evidence_id=f"tempo:{span.trace_id}:{span.span_id}", kind=span.kind, source="tempo",
            ))
    return tuple(sorted(spans, key=lambda s: (s.started_at, s.service, s.trace_id, s.span_id)))


@dataclass(frozen=True)
class TraceBatch:
    """Bounded batch of parsed traces from a trace provider."""

    spans: tuple[TraceSpan, ...] = ()
    unavailable_reason: str | None = None


class TargetTraceProvider:
    """Read incident traces through the same namespace routing as target tools."""

    def __init__(self, catalog=None, *, transport=None):
        self.catalog = catalog
        self.transport = transport

    async def query(self, scope: IncidentScope, start: datetime, end: datetime) -> TraceBatch:
        from k8s_incident_agent.lab.application_catalog import load_configured_application_catalog
        from k8s_incident_agent.targets.telemetry import TargetTelemetryClient

        catalog = self.catalog or load_configured_application_catalog()
        matches = [
            (source, endpoint) for source in catalog.telemetry_sources.list_sources()
            if (endpoint := source.trace_endpoints.get(scope.namespace)) is not None
            and endpoint.application_id == scope.target_id
            and endpoint.environment == scope.environment
        ]
        if len(matches) != 1:
            return TraceBatch(unavailable_reason="trace_endpoint_not_configured")
        source, endpoint = matches[0]
        from k8s_incident_agent.rca.service_registry import load_configured_service_registry

        registry = load_configured_service_registry()
        app = registry.applications.get(scope.target_id)
        if app is None or scope.namespace not in app.namespaces:
            return TraceBatch(unavailable_reason="trace_scope_mismatch")
        descriptors = list(app.services)
        lab_app = next((a for a in catalog.list_applications() if a.application_id == scope.target_id), None)
        if lab_app is not None:
            descriptors.extend(lab_app.services)
        aliases = {}
        for service in descriptors:
            for alias in service.aliases:
                aliases.setdefault(alias, []).append(service.service_id)
        resolver = CanonicalIdentityResolver(
            target_id=scope.target_id, environment=scope.environment, namespace=scope.namespace,
            service_names=[s.service_id for s in descriptors], aliases=aliases,
        )
        if not scope.service or resolver.resolve(scope.service).service is None:
            return TraceBatch(unavailable_reason="trace_service_not_configured")
        client = TargetTelemetryClient(source, namespace=scope.namespace, transport=self.transport, timeout_seconds=5)
        result = await client.query_traces_result(
            scope.service, start=start.isoformat(), end=end.isoformat(), limit=20,
        )
        if result.unavailable_reason:
            return TraceBatch(unavailable_reason=result.unavailable_reason)
        spans = tuple(s for trace in result.traces for s in parse_tempo_traces(trace, resolver))
        return TraceBatch(spans=tuple(s for s in spans if start <= s.started_at <= end))


@runtime_checkable
class TraceProvider(Protocol):
    """Protocol for fetching trace telemetry within an incident scope."""

    async def query(
        self, scope: IncidentScope, start: datetime, end: datetime
    ) -> TraceBatch | tuple[TraceSpan, ...] | list[TraceSpan]: ...


@runtime_checkable
class TopologyProvider(Protocol):
    """Protocol for querying topology/runtime dependency edges."""

    async def query(
        self, scope: IncidentScope, start: datetime, end: datetime
    ) -> tuple[EdgeObservation, ...]: ...


__all__ = [
    "TopologyProvider",
    "TraceBatch",
    "TraceProvider",
    "TargetTraceProvider",
    "parse_tempo_traces",
]
