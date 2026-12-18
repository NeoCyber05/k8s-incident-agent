"""Unit tests for immutable incident snapshot assembly."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from datetime import datetime, timezone
from typing import Any

import pytest

from k8s_incident_agent.agent.gala.config import GalaConfig
from k8s_incident_agent.agent.gala.models import (
    IncidentScope,
    IncidentSnapshot,
    MetricPoint,
    MetricSeries,
    ServiceKey,
    TraceSpan,
)
from k8s_incident_agent.agent.gala.providers import TraceBatch
from k8s_incident_agent.agent.gala.snapshot import build_incident_snapshot
from k8s_incident_agent.alerts.domain import AlertRecord, AlertStatus
from k8s_incident_agent.rca.evidence import EvidenceBundle, EvidenceItem
from k8s_incident_agent.rca.service_registry import (
    ApplicationDescriptor,
    ServiceDescriptor,
    ServiceRegistry,
)


def _alert() -> AlertRecord:
    return AlertRecord(
        id="alert-hotel-123",
        fingerprint="fp-hotel-high-latency",
        alert_name="HighLatency",
        service="frontend",
        environment="benchmark",
        severity="critical",
        status=AlertStatus.FIRING,
        starts_at=datetime(2026, 9, 23, 10, 0, 0, tzinfo=timezone.utc),
        labels={
            "target_id": "hotel-reservation",
            "namespace": "test-hotel-reservation",
            "environment": "benchmark",
            "service": "frontend",
        },
    )


def _span(caller_service: str, callee_service: str) -> TraceSpan:
    return TraceSpan(
        trace_id="trace-abc-123",
        span_id="span-child-456",
        parent_span_id="span-parent-123",
        service=ServiceKey("hotel-reservation", "benchmark", "test-hotel-reservation", callee_service),
        operation="HTTP GET /api/v1/geo",
        started_at=datetime(2026, 9, 23, 10, 1, 0, tzinfo=timezone.utc),
        duration_ms=45.2,
        error=False,
        evidence_id="tempo:trace-abc-123:span-child-456",
    )


class FakeTraceProvider:
    def __init__(self, spans: list[TraceSpan] | tuple[TraceSpan, ...] = (), fail: bool = False) -> None:
        self.spans = tuple(spans)
        self.fail = fail
        self.calls = 0

    async def query(self, scope: IncidentScope, start: datetime, end: datetime) -> TraceBatch:
        self.calls += 1
        if self.fail:
            return TraceBatch(spans=(), unavailable_reason="TRACE_UNAVAILABLE")
        return TraceBatch(spans=self.spans)


def _registry() -> ServiceRegistry:
    frontend = ServiceDescriptor(
        service_id="frontend",
        dependencies=("geo",),
    )
    geo = ServiceDescriptor(
        service_id="geo",
        dependencies=(),
    )
    app = ApplicationDescriptor(
        application_id="hotel-reservation",
        display_name="Hotel Reservation",
        namespaces=("test-hotel-reservation",),
        services=(frontend, geo),
    )
    return ServiceRegistry(applications={"hotel-reservation": app})


def _bundle() -> EvidenceBundle:
    metric_item = EvidenceItem(
        id="ev-metric",
        type="METRIC",
        query_template_id="http_requests_latency",
        parameters={
            "service": "frontend",
            "application": "hotel-reservation",
            "environment": "benchmark",
        },
        time_range={
            "start": "2026-09-23T09:50:00+00:00",
            "end": "2026-09-23T10:05:00+00:00",
        },
        checksum="checksum-metric-123",
        redacted_excerpt="Metric: request_latency | Latest: 0.5s",
        parsed=[
            {
                "labels": {"__name__": "http_requests_latency", "service": "frontend"},
                "values": [
                    {"timestamp": 1790157000.0, "value": 0.4},
                    {"timestamp": 1790157015.0, "value": 0.5},
                ],
            }
        ],
    )
    log_item = EvidenceItem(
        id="ev-log",
        type="LOG",
        query_template_id="error_logs",
        parameters={
            "service": "frontend",
            "application": "hotel-reservation",
            "environment": "benchmark",
        },
        time_range={
            "start": "2026-09-23T09:50:00+00:00",
            "end": "2026-09-23T10:05:00+00:00",
        },
        checksum="checksum-log-123",
        redacted_excerpt="ERROR: connection refused to geo",
        parsed=[
            {
                "timestamp": "2026-09-23T10:00:05+00:00",
                "severity": "ERROR",
                "message": "connection refused to geo",
                "service": "frontend",
                "attributes": {"client": "http"},
            }
        ],
    )
    return EvidenceBundle(
        alert_id="alert-hotel-123",
        window={
            "start": "2026-09-23T09:50:00+00:00",
            "end": "2026-09-23T10:05:00+00:00",
        },
        items=[metric_item, log_item],
        unavailable_sources=["LOKI_FALLBACK"],
    )


@pytest.mark.asyncio
async def test_snapshot_reuses_base_bundle_without_recollecting() -> None:
    provider = FakeTraceProvider(spans=[_span("frontend", "geo")])
    alert = _alert()
    bundle = EvidenceBundle(
        alert_id=alert.id,
        window={"start": "2026-09-23T09:50:00+00:00", "end": "2026-09-23T10:05:00+00:00"},
        items=[_bundle().items[0]],  # ev-metric
        unavailable_sources=[],
    )
    snapshot = await build_incident_snapshot(alert, bundle, provider, _registry(), GalaConfig())

    assert snapshot.base_evidence_ids == ("ev-metric",)
    assert provider.calls == 1
    with pytest.raises(FrozenInstanceError):
        snapshot.namespace = "other"  # type: ignore[misc]


@pytest.mark.asyncio
async def test_snapshot_parses_metrics_logs_traces_and_dependencies() -> None:
    provider = FakeTraceProvider(spans=[_span("frontend", "geo")])
    snapshot = await build_incident_snapshot(_alert(), _bundle(), provider, _registry(), GalaConfig())

    assert snapshot.target_id == "hotel-reservation"
    assert snapshot.environment == "benchmark"
    assert snapshot.namespace == "test-hotel-reservation"
    assert snapshot.tau is None
    assert snapshot.tau_source is None
    assert len(snapshot.metrics) == 1
    assert snapshot.metrics[0].service == ServiceKey("hotel-reservation", "benchmark", "test-hotel-reservation", "frontend")
    assert len(snapshot.metrics[0].points) == 2

    assert len(snapshot.logs) == 1
    assert snapshot.logs[0].service == ServiceKey("hotel-reservation", "benchmark", "test-hotel-reservation", "frontend")
    assert snapshot.logs[0].severity == "ERROR"

    assert len(snapshot.traces) == 1
    assert snapshot.traces[0].service == ServiceKey("hotel-reservation", "benchmark", "test-hotel-reservation", "geo")

    assert len(snapshot.registry_dependencies) == 1
    dep = snapshot.registry_dependencies[0]
    assert dep.caller.service_name == "frontend"
    assert dep.callee.service_name == "geo"
    assert dep.source == "registry"

    assert "LOKI_FALLBACK" in snapshot.unavailable_sources


@pytest.mark.asyncio
async def test_snapshot_with_anomaly_time_returns_new_immutable_instance() -> None:
    provider = FakeTraceProvider(spans=[])
    snapshot = await build_incident_snapshot(_alert(), _bundle(), provider, _registry(), GalaConfig())

    tau = datetime(2026, 9, 23, 10, 0, 15, tzinfo=timezone.utc)
    updated = snapshot.with_anomaly_time(tau, "fcadl")

    assert snapshot.tau is None
    assert updated.tau == tau
    assert updated.tau_source == "fcadl"
    assert updated.snapshot_id != snapshot.snapshot_id
    assert "fcadl" in updated.snapshot_id
    assert str(int(tau.timestamp())) in updated.snapshot_id
    assert updated.metrics == snapshot.metrics


@pytest.mark.asyncio
async def test_snapshot_captures_trace_provider_failure_in_unavailable_sources() -> None:
    provider = FakeTraceProvider(spans=[], fail=True)
    snapshot = await build_incident_snapshot(_alert(), _bundle(), provider, _registry(), GalaConfig())

    assert len(snapshot.traces) == 0
    assert "TRACE_UNAVAILABLE" in snapshot.unavailable_sources
    assert "LOKI_FALLBACK" in snapshot.unavailable_sources
