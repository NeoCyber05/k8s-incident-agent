from datetime import datetime, timezone

import pytest

from k8s_incident_agent.alerts.domain import AlertRecord
from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.rca.evidence import EvidenceBundle, EvidenceCollector, EvidenceItem
from k8s_incident_agent.rca.service_registry import LogBinding, SignalPlan
from k8s_incident_agent.rca.trace import TraceEventKind, TraceEventStatus, TraceRecorder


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
async def test_evidence_gateway_records_action_before_call_and_observation_after(monkeypatch):
    monkeypatch.setattr(settings, "PROVIDER_GATEWAY_ENABLED", True)
    order = []

    class OrderedGateway(FakeEvidenceGateway):
        async def collect(self, input, plan):
            order.append("gateway_call")
            return await super().collect(input, plan)

    recorder = TraceRecorder()

    def sink(draft):
        order.append(draft.kind.value)
        recorder.record(draft)

    alert = AlertRecord.raise_alert(
        fingerprint="fp-gateway-trace",
        alert_name="HighErrorRate",
        service="checkout-api",
        environment="production",
        severity="critical",
        starts_at=datetime.now(timezone.utc),
        labels={"service": "checkout-api", "token": "do-not-record"},
    )
    collector = EvidenceCollector(
        evidence_gateway=OrderedGateway(),
        benchmark_provider=None,
        trace_sink=sink,
    )

    await collector.collect(alert)

    assert order == ["tool_action", "gateway_call", "observation"]
    assert [event.status for event in recorder.events] == [
        TraceEventStatus.RUNNING,
        TraceEventStatus.COMPLETED,
    ]
    assert all(event.tool == "evidence_gateway.collect" for event in recorder.events)
    assert recorder.events[1].evidence_ids == ["ev-gateway"]
    assert "do-not-record" not in repr(recorder.events)


@pytest.mark.asyncio
async def test_collector_records_each_provider_call_at_the_actual_boundary(monkeypatch):
    monkeypatch.setattr(settings, "PROVIDER_GATEWAY_ENABLED", False)
    order = []
    recorder = TraceRecorder()

    def sink(draft):
        order.append(f"trace:{draft.kind.value}:{draft.tool}")
        recorder.record(draft)

    class Benchmark:
        async def collect(self, alert, start, end):
            order.append("call:benchmark_evidence.collect")
            return [
                EvidenceItem(
                    id="ev-benchmark",
                    type="RUNBOOK",
                    query_template_id="fixture",
                    parameters={},
                    time_range={},
                    checksum="benchmark",
                    redacted_excerpt="bounded fixture",
                )
            ]

    class Prometheus:
        async def query(self, *args, **kwargs):
            order.append("call:query_prometheus_metric")
            return []

    class Loki:
        async def query(self, *args, **kwargs):
            order.append("call:query_loki_logs")
            raise RuntimeError("password=hunter2")

    class Signals:
        def plan_for(self, signal_family, alert_name):
            return SignalPlan(
                family="errors",
                metric_templates=("metric-errors",),
                log_templates=("error_logs",),
            )

    class Context:
        application_id = "checkout-app"

        def metric_templates_for(self, family, defaults):
            return defaults

        def selected_log_bindings(self, labels):
            return (LogBinding(profile="raw_text", templates=("error_logs",)),)

    class Services:
        default_log_profiles = ("raw_text",)

        def resolve(self, *args, **kwargs):
            return Context()

    alert = AlertRecord.raise_alert(
        fingerprint="fp-provider-order",
        alert_name="HighErrorRate",
        service="checkout-api",
        environment="production",
        severity="critical",
        starts_at=datetime.now(timezone.utc),
    )
    collector = EvidenceCollector(
        prom_client=Prometheus(),
        loki_client=Loki(),
        benchmark_provider=Benchmark(),
        signal_registry=Signals(),
        service_registry=Services(),
        trace_sink=sink,
    )

    bundle = await collector.collect(alert)

    assert order == [
        "trace:tool_action:benchmark_evidence.collect",
        "call:benchmark_evidence.collect",
        "trace:observation:benchmark_evidence.collect",
        "trace:tool_action:query_prometheus_metric",
        "call:query_prometheus_metric",
        "trace:observation:query_prometheus_metric",
        "trace:tool_action:query_loki_logs",
        "call:query_loki_logs",
        "trace:observation:query_loki_logs",
    ]
    observations = [
        event for event in recorder.events if event.kind == TraceEventKind.OBSERVATION
    ]
    assert [event.status for event in observations] == [
        TraceEventStatus.COMPLETED,
        TraceEventStatus.UNAVAILABLE,
        TraceEventStatus.FAILED,
    ]
    assert "PROMETHEUS" not in bundle.unavailable_sources
    assert "LOKI" in bundle.unavailable_sources
    assert "hunter2" not in repr(recorder.events)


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
