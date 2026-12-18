"""Contract tests for parsing Istio Prometheus telemetry into EdgeObservations."""

from __future__ import annotations

from datetime import datetime, timezone
import pytest

from k8s_incident_agent.agent.gala.identity import CanonicalIdentityResolver
from k8s_incident_agent.agent.gala.models import EdgeObservation, ServiceKey
from k8s_incident_agent.agent.gala.topology import parse_istio_traffic


def _resolver() -> CanonicalIdentityResolver:
    return CanonicalIdentityResolver(
        target_id="hotel-reservation",
        environment="benchmark",
        namespace="test-hotel-reservation",
        service_names=("frontend", "geo", "profile"),
    )


def test_parse_istio_traffic_extracts_edges_and_errors() -> None:
    now = datetime(2026, 9, 23, 10, 0, 0, tzinfo=timezone.utc)
    istio_results = [
        {
            "metric": {
                "__name__": "istio_requests_total",
                "source_workload": "frontend",
                "destination_workload": "geo",
                "response_code": "200",
            },
            "values": [[now.timestamp(), "150"]],
        },
        {
            "metric": {
                "__name__": "istio_requests_total",
                "source_workload": "frontend",
                "destination_workload": "geo",
                "response_code": "503",
            },
            "values": [[now.timestamp(), "25"]],
        },
        {
            "metric": {
                "__name__": "istio_requests_total",
                "source_workload": "frontend",
                "destination_workload": "profile",
                "response_code": "200",
            },
            "values": [[now.timestamp(), "80"]],
        },
    ]

    edges = parse_istio_traffic(istio_results, _resolver(), observed_at=now)

    assert len(edges) == 2
    frontend_geo = next(e for e in edges if e.caller.service_name == "frontend" and e.callee.service_name == "geo")
    assert frontend_geo.source == "istio"
    assert frontend_geo.call_count == 175
    assert frontend_geo.error_count == 25
    assert frontend_geo.propagates_failure is True
    assert frontend_geo.causal_claim_allowed is True

    frontend_profile = next(e for e in edges if e.caller.service_name == "frontend" and e.callee.service_name == "profile")
    assert frontend_profile.call_count == 80
    assert frontend_profile.error_count == 0
    assert frontend_profile.propagates_failure is False
