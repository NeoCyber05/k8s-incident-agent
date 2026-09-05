from datetime import datetime, timezone

import pytest

from aiops_its.alerts.domain import AlertRecord
from aiops_its.platform_kernel.config import settings
from aiops_its.rca.evidence import EvidenceBundle, EvidenceCollector, EvidenceItem


class FakeEvidenceGateway:
    def __init__(self):
        self.calls = []

    async def collect(self, input, plan):
        self.calls.append((input, plan))
        return EvidenceBundle(
            alert_id=input.display_context.alert_id,
            window=plan["window"],
            items=[
                EvidenceItem(
                    id="ev-gateway",
                    type="METRIC",
                    query_template_id="http_requests_5xx_rate",
                    parameters={"service": input.control_intent.service},
                    time_range=plan["window"],
                    checksum="gateway",
                    redacted_excerpt="5xx=0.2",
                )
            ],
        )


@pytest.mark.asyncio
async def test_evidence_collector_routes_live_collection_through_gateway(monkeypatch):
    monkeypatch.setattr(settings, "PROVIDER_GATEWAY_ENABLED", True)
    alert = AlertRecord.raise_alert(
        fingerprint="fp-gateway",
        alert_name="HighErrorRate",
        service="checkout-api",
        environment="production",
        severity="critical",
        starts_at=datetime.now(timezone.utc),
        labels={"service": "checkout-api", "token": "do-not-forward"},
    )
    gateway = FakeEvidenceGateway()
    collector = EvidenceCollector(
        evidence_gateway=gateway,
        benchmark_provider=None,
    )

    bundle = await collector.collect(alert)

    assert bundle.items[0].id == "ev-gateway"
    assert len(gateway.calls) == 1
    compiled, plan = gateway.calls[0]
    assert compiled.control_intent.service == "checkout-api"
    assert compiled.display_context.labels["token"] == "[REDACTED]"
    assert plan["alert_id"] == alert.id


@pytest.mark.asyncio
async def test_evidence_collector_does_not_construct_benchmark_provider_by_default(monkeypatch):
    monkeypatch.setattr(settings, "PROVIDER_GATEWAY_ENABLED", False)
    alert = AlertRecord.raise_alert(
        fingerprint="fp-live-only",
        alert_name="HighErrorRate",
        service="checkout-api",
        environment="production",
        severity="critical",
        starts_at=datetime.now(timezone.utc),
    )

    class EmptyClient:
        async def query(self, *args, **kwargs):
            return []

    bundle = await EvidenceCollector(
        prom_client=EmptyClient(),
        loki_client=EmptyClient(),
        benchmark_provider=None,
    ).collect(alert)

    assert bundle.items == []
    assert "BENCHMARK_FIXTURE" not in bundle.unavailable_sources
