from datetime import datetime, timezone
from pathlib import Path

import pytest

from k8s_incident_agent.alerts.domain import AlertRecord
from k8s_incident_agent.rca.evidence import EvidenceCollector, EvidenceItem
from k8s_incident_agent.rca.log_profiles import load_log_profiles, default_log_profiles_path
from k8s_incident_agent.rca.service_registry import (
    ApplicationDescriptor,
    LogBinding,
    ServiceDescriptor,
    ServiceRegistry,
    load_metric_queries,
    load_service_registry,
    load_signal_families,
)


ROOT = Path(__file__).resolve().parents[3]


def test_service_registry_resolves_workload_specific_profiles():
    registry = load_service_registry(ROOT / "config" / "service_catalog.yaml")

    nginx = registry.resolve(
        "gateway",
        environment="development",
        labels={"container": "nginx"},
    )
    assert nginx.application_id == "k8s-incident-agent-local"
    assert nginx.service_id == "api-gateway"
    assert [(binding.profile, binding.templates) for binding in nginx.selected_log_bindings({"container": "nginx"})] == [
        ("nginx_access", ("error_logs", "timeout_logs"))
    ]

    json_logs = registry.resolve(
        "sample-service",
        environment="development",
        labels={"container": "sample-service"},
    )
    assert [binding.profile for binding in json_logs.selected_log_bindings({"container": "sample-service"})] == [
        "application_json"
    ]
    assert json_logs.metric_templates_for("request_latency") == ("http_request_p95_latency",)


def test_aiopslab_namespace_resolves_dynamic_service():
    registry = load_service_registry(ROOT / "config" / "service_catalog.yaml")
    context = registry.resolve(
        "reservation-worker",
        environment="benchmark",
        labels={"namespace": "test-hotel-reservation"},
    )
    assert context.application_id == "hotel-reservation"
    assert context.service_id == "reservation-worker"
    assert context.resolution_rule == "namespace_discovery"
    assert context.log_bindings == ()


def test_signal_family_uses_alert_alias_only_as_compatibility_fallback():
    registry = load_signal_families(ROOT / "config" / "signal_families.yaml")
    assert registry.plan_for(None, "HighRequestLatency").family == "request_latency"
    assert registry.plan_for("request_error_rate", "HighRequestLatency").family == "request_error_rate"
    assert registry.plan_for(None, "NewAlert").family == "generic"


def test_metric_query_registry_renders_sanitized_labels_and_generic_fallback():
    registry = load_metric_queries(ROOT / "config" / "metric_queries.yaml")

    query, resolved, fallback = registry.render(
        "http_requests_5xx_rate",
        {"service": "sample service", "environment": "dev/prod"},
    )
    assert resolved == "http_requests_5xx_rate"
    assert fallback is False
    assert 'service="sample_service"' in query

    _, resolved, fallback = registry.render("service_specific_intent", {"service": "api"})
    assert resolved == "generic_request_rate"
    assert fallback is True


class RecordingPrometheus:
    def __init__(self):
        self.calls = []

    async def query(self, template_id, params, start, end):
        self.calls.append((template_id, params.copy()))
        return [
            EvidenceItem(
                id=f"metric-{template_id}",
                type="METRIC",
                query_template_id=template_id,
                parameters=params,
                time_range={"start": start.isoformat(), "end": end.isoformat()},
                checksum="metric",
                redacted_excerpt="metric observation",
            )
        ]


class RecordingLoki:
    def __init__(self):
        self.calls = []

    async def query(self, template_id, params, start, end, log_type=None):
        self.calls.append((template_id, log_type, params.copy()))
        return [
            EvidenceItem(
                id=f"log-{log_type}-{template_id}",
                type="LOG",
                query_template_id=template_id,
                parameters=params,
                time_range={"start": start.isoformat(), "end": end.isoformat()},
                checksum="log",
                redacted_excerpt="log observation",
            )
        ]


@pytest.mark.asyncio
async def test_collector_plans_service_and_signal_without_code_branches():
    prom = RecordingPrometheus()
    loki = RecordingLoki()
    collector = EvidenceCollector(
        prom_client=prom,
        loki_client=loki,
        registry=load_log_profiles(default_log_profiles_path()),
        service_registry=load_service_registry(ROOT / "config" / "service_catalog.yaml"),
        signal_registry=load_signal_families(ROOT / "config" / "signal_families.yaml"),
    )
    alert = AlertRecord.raise_alert(
        fingerprint="gateway-latency",
        alert_name="SomeNewLatencyAlert",
        service="edge-gateway",
        environment="development",
        severity="warning",
        starts_at=datetime(2026, 8, 30, 10, tzinfo=timezone.utc),
        labels={"signal_family": "request_latency", "container": "nginx"},
    )

    bundle = await collector.collect(alert)

    assert [call[0] for call in prom.calls] == ["http_request_p95_latency"]
    assert [(call[0], call[1]) for call in loki.calls] == [("timeout_logs", "nginx_access")]
    assert all(item.parameters["signal_family"] == "request_latency" for item in bundle.items)


@pytest.mark.asyncio
async def test_unknown_service_uses_explicit_raw_fallback():
    prom = RecordingPrometheus()
    loki = RecordingLoki()
    collector = EvidenceCollector(prom_client=prom, loki_client=loki)
    alert = AlertRecord.raise_alert(
        fingerprint="unknown-service",
        alert_name="UnregisteredAlert",
        service="new-java-service",
        environment="development",
        severity="warning",
        starts_at=datetime(2026, 8, 30, 10, tzinfo=timezone.utc),
    )

    bundle = await collector.collect(alert)

    assert [(call[0], call[1]) for call in loki.calls] == [("error_logs", "raw_text")]
    log_item = next(item for item in bundle.items if item.type == "LOG")
    assert log_item.parameters["profile_log_type"] == "raw_text"


@pytest.mark.asyncio
async def test_multiple_profiles_keep_distinct_evidence_ids():
    prom = RecordingPrometheus()
    loki = RecordingLoki()
    registry = ServiceRegistry(
        applications={
            "multi-app": ApplicationDescriptor(
                application_id="multi-app",
                display_name="Multi-format app",
                services=(
                    ServiceDescriptor(
                        service_id="multi-service",
                        log_bindings=(
                            LogBinding(profile="application_json", templates=("error_logs",)),
                            LogBinding(profile="go_plain", templates=("error_logs",)),
                        ),
                    ),
                ),
            )
        }
    )
    collector = EvidenceCollector(
        prom_client=prom,
        loki_client=loki,
        registry=load_log_profiles(default_log_profiles_path()),
        service_registry=registry,
        signal_registry=load_signal_families(ROOT / "config" / "signal_families.yaml"),
    )
    alert = AlertRecord.raise_alert(
        fingerprint="multi-format",
        alert_name="HighErrorRate",
        service="multi-service",
        environment="test",
        severity="critical",
        starts_at=datetime(2026, 8, 30, 10, tzinfo=timezone.utc),
    )

    bundle = await collector.collect(alert)
    log_items = [item for item in bundle.items if item.type == "LOG"]
    assert len(log_items) == 2
    assert len({item.id for item in log_items}) == 2
    assert {item.parameters["profile_log_type"] for item in log_items} == {
        "application_json",
        "go_plain",
    }
