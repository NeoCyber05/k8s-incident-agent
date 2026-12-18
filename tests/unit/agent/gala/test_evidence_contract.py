"""Unit tests for derived evidence contracts and Prometheus series preservation."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

import httpx
import pytest

from k8s_incident_agent.agent.gala.models import IncidentSnapshot, ServiceKey
from k8s_incident_agent.agent.gala.snapshot import derived_evidence_item
from k8s_incident_agent.rca.evidence import PrometheusEvidenceClient, sanitize_evidence_item

START = datetime(2026, 9, 23, 10, 0, 0, tzinfo=timezone.utc)
END = datetime(2026, 9, 23, 10, 10, 0, tzinfo=timezone.utc)


def _snapshot() -> IncidentSnapshot:
    return IncidentSnapshot(
        snapshot_id="snap-test-123",
        alert_id="alert-123",
        target_id="hotel-reservation",
        environment="benchmark",
        namespace="test-hotel-reservation",
        window_start=START,
        window_end=END,
        tau=None,
        metrics=(),
        logs=(),
        traces=(),
        registry_dependencies=(),
        base_evidence_ids=("ev-metric",),
        unavailable_sources=(),
    )


def test_derived_evidence_is_persistence_compatible_and_deterministic() -> None:
    first = derived_evidence_item("LOCALIZATION", _snapshot(), [{"service": "geo", "rank": 1}])
    second = derived_evidence_item("LOCALIZATION", _snapshot(), [{"service": "geo", "rank": 1}])

    assert first.query_template_id == "gala.localization.v1"
    assert isinstance(first.parsed, list)
    assert first.metadata["content_digest"] == second.metadata["content_digest"]
    assert first.checksum == hashlib.sha256(first.redacted_excerpt.encode("utf-8")).hexdigest()
    assert first.id == second.id
    assert first.id.startswith("ev-gala-localization-")
    assert len(first.id.split("-")[-1]) == 24

    sanitized = sanitize_evidence_item(first)
    assert sanitized.id == first.id
    assert sanitized.checksum == first.checksum


def test_derived_evidence_redacts_sensitive_values_in_excerpt() -> None:
    payload = [
        {"service": "geo", "secret_key": "super-secret-password-123", "normal": "ok"}
    ]
    item = derived_evidence_item("DIAGNOSTIC", _snapshot(), payload)

    assert "super-secret-password-123" not in item.redacted_excerpt
    assert "[REDACTED]" in item.redacted_excerpt
    assert item.checksum == hashlib.sha256(item.redacted_excerpt.encode("utf-8")).hexdigest()


def test_derived_evidence_digest_is_independent_of_volatile_keys() -> None:
    first = derived_evidence_item(
        "LOCALIZATION",
        _snapshot(),
        [{"service": "geo", "rank": 1, "observed_at": "2026-09-23T10:00:00Z"}],
    )
    second = derived_evidence_item(
        "LOCALIZATION",
        _snapshot(),
        [{"service": "geo", "rank": 1, "observed_at": "2026-09-23T10:05:00Z"}],
    )
    assert first.metadata["content_digest"] == second.metadata["content_digest"]


def test_diagnostic_bundle_evidence_contract() -> None:
    from k8s_incident_agent.agent.gala.bundles import build_diagnostic_bundle, bundle_to_evidence
    snap = _snapshot()
    key = ServiceKey("hotel-reservation", "benchmark", "test-hotel-reservation", "geo")
    bundle = build_diagnostic_bundle(snap, key)
    evidence = bundle_to_evidence(bundle, snap)

    assert evidence.type == "DIAGNOSTIC"
    assert evidence.query_template_id == "gala.diagnostic.v1"
    assert evidence.id.startswith("ev-gala-diagnostic-")
    assert "content_digest" in evidence.metadata
    assert evidence.checksum == hashlib.sha256(evidence.redacted_excerpt.encode("utf-8")).hexdigest()

    sanitized = sanitize_evidence_item(evidence)
    assert sanitized.id == evidence.id
    assert sanitized.checksum == evidence.checksum


@pytest.mark.asyncio
async def test_prometheus_evidence_preserves_raw_labeled_series() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        data = {
            "status": "success",
            "data": {
                "resultType": "matrix",
                "result": [
                    {
                        "metric": {
                            "__name__": "request_latency_seconds",
                            "service": "checkout",
                            "job": "checkout-service",
                        },
                        "values": [
                            [1700000000.0, "0.2"],
                            [1700000015.0, "0.25"],
                        ],
                    }
                ],
            },
        }
        return httpx.Response(200, json=data)

    mock_transport = httpx.MockTransport(handler)
    client = PrometheusEvidenceClient(transport=mock_transport)
    items = await client.query("latency", {"service": "checkout"}, START, END)

    assert len(items) == 1
    item = items[0]
    assert item.type == "METRIC"
    assert isinstance(item.parsed, list)
    assert len(item.parsed) == 1
    assert item.parsed[0]["labels"]["__name__"] == "request_latency_seconds"
    assert item.parsed[0]["labels"]["service"] == "checkout"
    assert item.parsed[0]["labels"]["job"] == "checkout-service"
    assert item.parsed[0]["values"][0] == {"timestamp": 1_700_000_000.0, "value": 0.2}
    assert item.parsed[0]["values"][1] == {"timestamp": 1_700_000_015.0, "value": 0.25}


@pytest.mark.asyncio
async def test_prometheus_evidence_caps_series_and_points_and_records_metadata() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        results = []
        for i in range(250):
            values = [[1700000000.0 + j * 15, "0.1"] for j in range(1100)]
            results.append({
                "metric": {"__name__": f"metric_{i}", "instance": f"inst_{i}"},
                "values": values,
            })
        return httpx.Response(200, json={"status": "success", "data": {"result": results}})

    mock_transport = httpx.MockTransport(handler)
    client = PrometheusEvidenceClient(transport=mock_transport)
    items = await client.query("latency", {"service": "checkout"}, START, END)

    assert len(items) == 1
    item = items[0]
    assert len(item.parsed) == 200
    assert len(item.parsed[0]["values"]) == 1000
    assert item.metadata.get("truncated_series") == 50
    assert item.metadata.get("truncated_points") == 200 * 100
