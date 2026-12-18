from datetime import datetime, timezone
import pytest
import httpx

from k8s_incident_agent.alerts.domain import AlertRecord
from k8s_incident_agent.rca.evidence import EvidenceCollector, LokiEvidenceClient, PrometheusEvidenceClient


@pytest.mark.asyncio
async def test_clients_handle_network_errors_gracefully():
    # Points to non-existent ports to simulate downtime
    prom_client = PrometheusEvidenceClient(base_url="http://localhost:59999")
    loki_client = LokiEvidenceClient(base_url="http://localhost:59998")

    collector = EvidenceCollector(prom_client=prom_client, loki_client=loki_client)

    alert = AlertRecord.raise_alert(
        fingerprint="fp-down",
        alert_name="HighErrorRate",
        service="sample-service",
        environment="development",
        severity="critical",
        starts_at=datetime.now(timezone.utc),
    )

    bundle = await collector.collect(alert)
    assert len(bundle.items) == 0
    assert "PROMETHEUS" in bundle.unavailable_sources
    assert "LOKI" in bundle.unavailable_sources
