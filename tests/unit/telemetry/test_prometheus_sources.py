from __future__ import annotations

from pathlib import Path
from datetime import datetime, timedelta, timezone

import pytest

from k8s_incident_agent.lab.application_catalog import TelemetrySourceCatalog
from k8s_incident_agent.telemetry.prometheus import PrometheusClientFactory
from k8s_incident_agent.bff.telemetry import fetch_prometheus_targets, query_prometheus_range
from k8s_incident_agent.rca.evidence import PrometheusEvidenceClient


REPO_ROOT = Path(__file__).resolve().parents[3]
SOURCES_PATH = REPO_ROOT / "config" / "lab" / "telemetry_sources.yaml"


def test_factory_routes_aiopslab_to_its_configured_prometheus() -> None:
    source_catalog = TelemetrySourceCatalog.from_file(SOURCES_PATH)
    expected_url = str(source_catalog.get("aiopslab-cluster").prometheus_url).rstrip("/")
    factory = PrometheusClientFactory(source_catalog)

    client = factory.client("aiopslab-cluster")

    assert client.source_id == "aiopslab-cluster"
    assert client.base_url == expected_url


def test_factory_routes_local_source_without_implicit_fallback() -> None:
    factory = PrometheusClientFactory(TelemetrySourceCatalog.from_file(SOURCES_PATH))

    client = factory.client("vietops-local")

    assert client.source_id == "vietops-local"
    assert client.base_url == "http://prometheus:9090"


def test_factory_rejects_unknown_source() -> None:
    factory = PrometheusClientFactory(TelemetrySourceCatalog.from_file(SOURCES_PATH))

    with pytest.raises(KeyError, match="telemetry source 'missing' was not found"):
        factory.client("missing")


@pytest.mark.asyncio
async def test_dashboard_range_query_uses_the_requested_source_and_sanitizes_values() -> None:
    class SourceClient:
        async def query_range(self, expression, start, end, step):
            assert (expression, start, end, step) == ("up", 10, 20, "5s")
            return [{"metric": {"job": "cluster"}, "values": [[10, "NaN"], [20, "1"]]}]

    class SourceFactory:
        requested_source_id = None

        def client(self, source_id):
            self.requested_source_id = source_id
            return SourceClient()

    factory = SourceFactory()

    result = await query_prometheus_range(
        "up",
        10,
        20,
        "5s",
        source_id="aiopslab-cluster",
        client_factory=factory,
    )

    assert factory.requested_source_id == "aiopslab-cluster"
    assert result == [{"metric": {"job": "cluster"}, "values": [[10, "0"], [20, "1.0"]]}]


@pytest.mark.asyncio
async def test_rca_query_uses_source_from_evidence_parameters(monkeypatch) -> None:
    requested_urls: list[str] = []

    class EmptyResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"status": "success", "data": {"result": []}}

    class CapturingHttpClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return None

        async def get(self, url, params):
            requested_urls.append(url)
            return EmptyResponse()

    monkeypatch.setattr(
        "k8s_incident_agent.rca.evidence.httpx.AsyncClient",
        lambda **kwargs: CapturingHttpClient(),
    )
    source_catalog = TelemetrySourceCatalog.from_file(SOURCES_PATH)
    client = PrometheusEvidenceClient(source_catalog=source_catalog)
    start = datetime(2026, 9, 4, tzinfo=timezone.utc)

    await client.query(
        "generic_request_rate",
        {
            "service": "geo",
            "application": "hotel-reservation",
            "environment": "benchmark",
            "telemetry_source": "aiopslab-cluster",
        },
        start,
        start + timedelta(minutes=5),
    )

    expected_url = f"{str(source_catalog.get('aiopslab-cluster').prometheus_url).rstrip('/')}/api/v1/query_range"
    assert requested_urls == [expected_url]


@pytest.mark.asyncio
async def test_dashboard_targets_are_loaded_from_the_requested_source() -> None:
    class SourceClient:
        async def targets(self):
            return [{
                "labels": {"instance": "geo:9090", "job": "hotel-reservation"},
                "health": "up",
                "scrapeUrl": "http://geo:9090/metrics",
                "lastScrape": "2026-09-04T00:00:00Z",
                "lastScrapeDuration": 0.012,
            }]

    class SourceFactory:
        requested_source_id = None

        def client(self, source_id):
            self.requested_source_id = source_id
            return SourceClient()

    factory = SourceFactory()

    targets = await fetch_prometheus_targets(
        source_id="aiopslab-cluster",
        client_factory=factory,
    )

    assert factory.requested_source_id == "aiopslab-cluster"
    assert targets == [{
        "instance": "geo:9090",
        "job": "hotel-reservation",
        "namespace": None,
        "pod": None,
        "health": "up",
        "scrape_url": "http://geo:9090/metrics",
        "last_scrape": "2026-09-04T00:00:00Z",
        "last_duration_ms": 12.0,
    }]
