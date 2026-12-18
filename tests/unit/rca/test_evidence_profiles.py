from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import pytest

from k8s_incident_agent.alerts.domain import AlertRecord
from k8s_incident_agent.rca.evidence import (
    EvidenceCollector,
    EvidenceItem,
    LokiEvidenceClient,
    PrometheusEvidenceClient,
    redact_sensitive_text,
    sanitize_identifier,
)


class FakePrometheusClient:
    def __init__(self, fixture_path: Path):
        with open(fixture_path, "r", encoding="utf-8") as f:
            self.data = json.load(f)

    async def query(self, template_id: str, params: dict, start: datetime, end: datetime):
        return [
            EvidenceItem(
                id="ev-metric-1",
                type="METRIC",
                query_template_id=template_id,
                parameters=params,
                time_range={"start": start.isoformat(), "end": end.isoformat()},
                checksum="sha256:metric-checksum-1",
                redacted_excerpt="rate(http_requests_total{status=~'5..'}) = 0.35 req/s",
                freshness=datetime.now(timezone.utc),
            )
        ]


class FakeLokiClient:
    def __init__(self, fixture_path: Path):
        with open(fixture_path, "r", encoding="utf-8") as f:
            self.data = json.load(f)

    async def query(self, template_id: str, params: dict, start: datetime, end: datetime):
        raw_log = self.data["data"]["result"][0]["values"][0][1]
        redacted = redact_sensitive_text(raw_log)
        return [
            EvidenceItem(
                id="ev-log-1",
                type="LOG",
                query_template_id=template_id,
                parameters=params,
                time_range={"start": start.isoformat(), "end": end.isoformat()},
                checksum="sha256:log-checksum-1",
                redacted_excerpt=redacted,
                freshness=datetime.now(timezone.utc),
            )
        ]


@pytest.fixture
def fixtures_dir():
    return Path(__file__).parent.parent.parent / "fixtures"


@pytest.fixture
def high_error_alert():
    return AlertRecord.raise_alert(
        fingerprint="fp-test-1",
        alert_name="HighErrorRate",
        service="sample-service",
        environment="development",
        severity="critical",
        starts_at=datetime(2026, 8, 26, 10, 0, 0, tzinfo=timezone.utc),
    )


@pytest.mark.asyncio
async def test_high_error_profile_collects_metrics_and_redacted_logs(fixtures_dir, high_error_alert):
    prom_client = FakePrometheusClient(fixtures_dir / "prometheus" / "high_error_rate.json")
    loki_client = FakeLokiClient(fixtures_dir / "loki" / "connection_timeout.json")

    collector = EvidenceCollector(prom_client=prom_client, loki_client=loki_client)
    bundle = await collector.collect(high_error_alert)

    assert len(bundle.items) == 2
    types = {item.type for item in bundle.items}
    assert types == {"METRIC", "LOG"}

    # Check window
    for item in bundle.items:
        item_start = datetime.fromisoformat(item.time_range["start"])
        assert item_start <= high_error_alert.starts_at

    # Check secret redaction
    serialized = bundle.serialized_text()
    assert "secret-value-12345" not in serialized
    assert "[REDACTED]" in serialized


def test_sanitize_identifier():
    assert sanitize_identifier("sample-service_1") == "sample-service_1"
    assert sanitize_identifier("invalid service!@#$") == "invalid_service"


def test_redact_sensitive_text():
    text = "Authorization: Bearer my-super-secret-key-123, password=my_password"
    redacted = redact_sensitive_text(text)
    assert "my-super-secret-key-123" not in redacted
    assert "my_password" not in redacted
    assert "[REDACTED]" in redacted


class EmptyObservabilityResponse:
    def raise_for_status(self):
        return None

    def json(self):
        return {"data": {"result": []}}


class EmptyObservabilityClient:
    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return None

    async def get(self, url, params):
        return EmptyObservabilityResponse()


@pytest.mark.asyncio
async def test_empty_observability_results_do_not_create_evidence(monkeypatch):
    monkeypatch.setattr(
        "k8s_incident_agent.rca.evidence.httpx.AsyncClient",
        lambda **kwargs: EmptyObservabilityClient(),
    )
    start = datetime(2026, 8, 26, 10, 0, tzinfo=timezone.utc)
    end = start + timedelta(minutes=10)

    assert await PrometheusEvidenceClient().query("errors", {"service": "sample-service"}, start, end) == []
    assert await LokiEvidenceClient().query("errors", {"service": "sample-service"}, start, end) == []
