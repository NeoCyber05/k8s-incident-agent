"""Unit tests for bounded diagnostic bundle creation."""

from __future__ import annotations

from datetime import datetime, timezone
import pytest

from k8s_incident_agent.agent.gala.bundles import (
    DiagnosticContext,
    build_diagnostic_bundle,
    bundle_to_evidence,
)
from k8s_incident_agent.agent.gala.config import GalaConfig
from k8s_incident_agent.agent.gala.models import (
    DependencyGraph,
    DiagnosticBundle,
    EdgeObservation,
    IncidentSnapshot,
    LogRecord,
    MetricPoint,
    MetricSeries,
    ServiceKey,
    TraceSpan,
)


def _key(name: str) -> ServiceKey:
    return ServiceKey(
        target_id="hotel-reservation",
        environment="benchmark",
        namespace="test-hotel-reservation",
        service_name=name,
    )


def _snapshot(short_after_window: bool = False) -> IncidentSnapshot:
    tau = datetime(2026, 9, 22, 10, 0, 0, tzinfo=timezone.utc)
    start = datetime(2026, 9, 22, 9, 50, 0, tzinfo=timezone.utc)
    # If short_after_window is True, window_end is 10:05:00 instead of 10:10:00
    end = (
        datetime(2026, 9, 22, 10, 5, 0, tzinfo=timezone.utc)
        if short_after_window
        else datetime(2026, 9, 22, 10, 10, 0, tzinfo=timezone.utc)
    )
    return IncidentSnapshot(
        snapshot_id="snap-bundle-1",
        alert_id="alert-1",
        target_id="hotel-reservation",
        environment="benchmark",
        namespace="test-hotel-reservation",
        window_start=start,
        window_end=end,
        tau=tau,
        tau_source="fcadl",
        metrics=(),
        logs=(),
        traces=(),
        registry_dependencies=(),
        base_evidence_ids=(),
        unavailable_sources=(),
    )


def _oversized_snapshot() -> IncidentSnapshot:
    tau = datetime(2026, 9, 22, 10, 0, 0, tzinfo=timezone.utc)
    start = datetime(2026, 9, 22, 9, 50, 0, tzinfo=timezone.utc)
    end = datetime(2026, 9, 22, 10, 10, 0, tzinfo=timezone.utc)

    # Mix of INFO and ERROR logs
    logs = [
        LogRecord(
            timestamp=datetime(2026, 9, 22, 9, 52, 0, tzinfo=timezone.utc),
            service=_key("geo"),
            severity="INFO",
            message="Health check ok",
            labels=(),
            evidence_id="log-1",
        ),
        LogRecord(
            timestamp=datetime(2026, 9, 22, 10, 1, 0, tzinfo=timezone.utc),
            service=_key("geo"),
            severity="ERROR",
            message="Database connection timeout",
            labels=(),
            evidence_id="log-2",
        ),
    ]

    # 150 traces (exceeds cap of 100)
    spans = [
        TraceSpan(
            trace_id=f"t-{i}",
            span_id=f"s-{i}",
            parent_span_id=None,
            service=_key("geo"),
            operation="GET /geo",
            started_at=datetime(2026, 9, 22, 10, 0, i % 60, tzinfo=timezone.utc),
            duration_ms=10.0 + (i if i % 10 == 0 else 0.0),
            error=(i % 25 == 0),
            evidence_id=f"span-{i}",
        )
        for i in range(150)
    ]

    return IncidentSnapshot(
        snapshot_id="snap-oversized",
        alert_id="alert-1",
        target_id="hotel-reservation",
        environment="benchmark",
        namespace="test-hotel-reservation",
        window_start=start,
        window_end=end,
        tau=tau,
        tau_source="fcadl",
        metrics=(),
        logs=tuple(logs),
        traces=tuple(spans),
        registry_dependencies=(),
        base_evidence_ids=(),
        unavailable_sources=(),
    )


def _context(token_cap: int = 4000) -> DiagnosticContext:
    return DiagnosticContext(
        graph=DependencyGraph(),
        config=GalaConfig(diagnostic_prompt_token_cap=token_cap),
        token_cap=token_cap,
    )


def test_bundle_clips_tau_window_and_records_clipping() -> None:
    bundle = build_diagnostic_bundle(_snapshot(short_after_window=True), _key("geo"), _context())
    assert bundle.window_clipped is True
    assert bundle.window["start"] == "2026-09-22T09:50:00+00:00"


def test_bundle_keeps_errors_before_representative_traces() -> None:
    bundle = build_diagnostic_bundle(_oversized_snapshot(), _key("geo"), _context(token_cap=4000))
    assert bundle.logs[0].severity == "ERROR"
    assert len(bundle.trace_spans) <= 100
    assert bundle.omitted_counts["trace_spans"] > 0


def test_bundle_to_evidence_serializes_correctly() -> None:
    snap = _oversized_snapshot()
    bundle = build_diagnostic_bundle(snap, _key("geo"), _context())
    evidence = bundle_to_evidence(bundle, snap)

    assert evidence.type == "DIAGNOSTIC"
    assert evidence.query_template_id == "gala.diagnostic.v1"
    assert evidence.id.startswith("ev-gala-diagnostic-")
    assert isinstance(evidence.parsed, list)
    assert evidence.parsed[0]["service"]["service_name"] == "geo"
    assert evidence.checksum != ""
