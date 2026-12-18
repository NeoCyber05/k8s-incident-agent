from __future__ import annotations

import pytest

from k8s_incident_agent.bff import telemetry
from k8s_incident_agent.bff.api import get_canonical_signal_range


@pytest.mark.asyncio
async def test_scrape_target_exposes_discovered_kubernetes_identity() -> None:
    class Client:
        async def targets(self):
            return [{
                "labels": {"job": "istio-mesh", "instance": "10.0.0.1:15090"},
                "discoveredLabels": {
                    "__meta_kubernetes_namespace": "test-hotel-reservation",
                    "__meta_kubernetes_pod_name": "geo-567cf598cf-r7xtk",
                },
                "health": "up",
            }]

    class Factory:
        def client(self, source_id: str):
            return Client()

    targets = await telemetry.fetch_prometheus_targets("aiopslab-cluster", client_factory=Factory())
    assert targets[0]["namespace"] == "test-hotel-reservation"
    assert targets[0]["pod"] == "geo-567cf598cf-r7xtk"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("application_id", "expected_service"),
    [("hotel-reservation", "geo"), ("social-network", "user-service")],
)
async def test_application_snapshot_uses_its_services_and_preserves_missing_samples(
    monkeypatch: pytest.MonkeyPatch, application_id: str, expected_service: str
) -> None:
    async def no_samples(query: str, source_id: str | None = None):
        return []

    async def no_targets(source_id: str | None = None):
        return []

    async def no_logs():
        return []

    monkeypatch.setattr(telemetry, "query_prometheus_instant", no_samples)
    monkeypatch.setattr(telemetry, "fetch_prometheus_targets", no_targets)
    monkeypatch.setattr(telemetry, "fetch_loki_services", no_logs)

    snapshot = await telemetry.get_system_telemetry_snapshot(application_id=application_id)

    assert expected_service in {service["name"] for service in snapshot["services"]}
    assert "sample-service" not in {service["name"] for service in snapshot["services"]}
    assert snapshot["golden_signals"]["request_rate_rps"] is None
    assert snapshot["golden_signals"]["error_rate_percent"] is None
    assert snapshot["golden_signals"]["p95_latency_ms"] is None


@pytest.mark.asyncio
async def test_application_snapshot_reports_real_service_cpu_samples(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def samples(query: str, source_id: str | None = None):
        if "container_cpu_usage_seconds_total" in query:
            return [{"metric": {"pod": "geo-567cf598cf-r7xtk"}, "value": [1, "0.125"]}]
        return []

    async def no_targets(source_id: str | None = None):
        return []

    async def no_logs():
        return []

    monkeypatch.setattr(telemetry, "query_prometheus_instant", samples)
    monkeypatch.setattr(telemetry, "fetch_prometheus_targets", no_targets)
    monkeypatch.setattr(telemetry, "fetch_loki_services", no_logs)

    snapshot = await telemetry.get_system_telemetry_snapshot(application_id="hotel-reservation")

    services = {service["name"]: service for service in snapshot["services"]}
    assert services["geo"]["cpu_cores"] == 0.125
    assert services["profile"]["cpu_cores"] is None
    assert snapshot["golden_signals"]["cpu_cores_total"] == 0.125


@pytest.mark.asyncio
async def test_application_service_status_uses_its_own_proxy_target(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def no_samples(query: str, source_id: str | None = None):
        return []

    async def targets(source_id: str | None = None):
        return [
            {"job": "istio-mesh", "namespace": "test-hotel-reservation", "pod": "geo-567cf598cf-r7xtk", "health": "up"},
            {"job": "istio-mesh", "namespace": "test-social-network", "pod": "profile-567cf598cf-r7xtk", "health": "up"},
        ]

    async def no_logs():
        return []

    monkeypatch.setattr(telemetry, "query_prometheus_instant", no_samples)
    monkeypatch.setattr(telemetry, "fetch_prometheus_targets", targets)
    monkeypatch.setattr(telemetry, "fetch_loki_services", no_logs)

    snapshot = await telemetry.get_system_telemetry_snapshot(application_id="hotel-reservation")
    services = {service["name"]: service for service in snapshot["services"]}

    assert services["geo"]["status"] == "UP"
    assert services["profile"]["status"] == "UNKNOWN"
    assert services["geo"]["namespace"] == "test-hotel-reservation"


@pytest.mark.asyncio
async def test_canonical_range_converts_recording_rule_units_for_dashboard(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queries: dict[str, str] = {}

    async def capture(query: str, start: float, end: float, step: str, source_id: str):
        queries[signal] = query
        return []

    monkeypatch.setattr(telemetry, "query_prometheus_range", capture)
    for signal in ("errors", "latency_p95", "saturation"):
        await get_canonical_signal_range(
            signal=signal, application_id="hotel-reservation", start=1, end=2, step="15s", source_id=None
        )

    assert queries["errors"].endswith("* 100")
    assert queries["latency_p95"].endswith("* 1000")
    assert " == " in queries["latency_p95"]
    assert 'container_cpu_usage_seconds_total{namespace="test-hotel-reservation"' in queries["saturation"]


@pytest.mark.asyncio
async def test_non_finite_latency_is_missing_instead_of_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    async def samples(query: str, source_id: str | None = None):
        if "app:http_request_duration:p95" in query:
            return [{"metric": {}, "value": [1, "NaN"]}]
        return []

    async def no_targets(source_id: str | None = None):
        return []

    async def no_logs():
        return []

    monkeypatch.setattr(telemetry, "query_prometheus_instant", samples)
    monkeypatch.setattr(telemetry, "fetch_prometheus_targets", no_targets)
    monkeypatch.setattr(telemetry, "fetch_loki_services", no_logs)

    snapshot = await telemetry.get_system_telemetry_snapshot(application_id="hotel-reservation")

    assert snapshot["golden_signals"]["p95_latency_ms"] is None
