from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest
from pydantic import ValidationError

from k8s_incident_agent.agent.gala.config import GalaConfig
from k8s_incident_agent.agent.gala.identity import CanonicalIdentityResolver
from k8s_incident_agent.agent.gala.models import IncidentScope
from k8s_incident_agent.agent.gala.providers import TargetTraceProvider, parse_tempo_traces
from k8s_incident_agent.agent.gala.snapshot import build_incident_snapshot
from k8s_incident_agent.agent.gala.topology import TopologyBuilder, extract_trace_edges
from k8s_incident_agent.lab.application_catalog import TelemetrySource, TelemetrySourceCatalog
from k8s_incident_agent.rca.evidence import EvidenceBundle
from k8s_incident_agent.rca.traces import TempoEvidenceClient
from k8s_incident_agent.targets.telemetry import TargetTelemetryClient
from k8s_incident_agent.telemetry.tempo import parse_otlp_trace


TRACE_ID = "00000000000000000000000000000001"
AT = datetime(2026, 10, 15, 3, 0, tzinfo=timezone.utc)
START, END = AT - timedelta(seconds=30), AT + timedelta(seconds=1)
NAMESPACE = "test-hotel-reservation"


def trace_payload():
    batches = []
    for service, span_id, parent in (("frontend", "0000000000000001", None), ("geo", "0000000000000002", "0000000000000001")):
        attributes = {"service.name": service, "service.namespace": NAMESPACE,
                      "cloud.application": "hotel-reservation", "deployment.environment": "benchmark"}
        span = {"traceId": TRACE_ID, "spanId": span_id, "name": "GET /work", "kind": "SPAN_KIND_SERVER",
                "startTimeUnixNano": str(int(AT.timestamp()) * 1_000_000_000),
                "endTimeUnixNano": str(int(AT.timestamp()) * 1_000_000_000 + 10_000_000), "status": {"code": 2}}
        if parent:
            span["parentSpanId"] = parent
        batches.append({"resource": {"attributes": [{"key": k, "value": {"stringValue": v}} for k, v in attributes.items()]},
                        "scopeSpans": [{"spans": [span]}]})
    return {"traceID": TRACE_ID, "batches": batches}


def source():
    return TelemetrySource.model_validate({
        "source_id": "aiopslab-cluster", "prometheus_url": "http://prometheus:9090",
        "loki_url": "http://loki:3100", "alertmanager_url": "http://alertmanager:9093",
        "trace_endpoints": {NAMESPACE: {"backend": "tempo", "url": "http://tempo:3200",
                                     "application_id": "hotel-reservation", "environment": "benchmark"}},
    })


def resolver():
    return CanonicalIdentityResolver(target_id="hotel-reservation", environment="benchmark",
                                     namespace=NAMESPACE, service_names=("frontend", "geo"))


def client_for(handler):
    return TargetTelemetryClient(source(), namespace=NAMESPACE, transport=httpx.MockTransport(handler))


@pytest.mark.asyncio
async def test_normal_traces_are_scoped_bounded_and_fetched_as_json():
    requests = []

    def handler(request):
        requests.append(request)
        if request.url.path == "/api/search":
            query = request.url.params["q"]
            for term in ('resource.service.name = "frontend"', f'resource.service.namespace = "{NAMESPACE}"',
                         'resource.cloud.application = "hotel-reservation"', 'resource.deployment.environment = "benchmark"',
                         'name = "GET /work"'):
                assert term in query
            assert "status = error" not in query
            assert request.url.params["limit"] == "100"
            assert request.url.params["start"] == str(int(START.timestamp()))
            return httpx.Response(200, json={"traces": [{"traceID": TRACE_ID}, {"traceID": TRACE_ID}]})
        assert request.headers["accept"] == "application/json"
        return httpx.Response(200, json=trace_payload())

    result = await client_for(handler).query_traces_result(
        "frontend", operation="GET /work", start=START.isoformat(), end=END.isoformat(), limit=500,
    )
    assert result.unavailable_reason is None
    assert len(result.traces) == 1 and len(requests) == 2


@pytest.mark.asyncio
async def test_scope_is_checked_on_fetched_batches_and_foreign_spans_never_escape():
    payload = trace_payload()
    foreign = deepcopy(payload["batches"][1])
    foreign["resource"]["attributes"][1]["value"]["stringValue"] = "another-namespace"
    payload["batches"].append(foreign)

    def handler(request):
        return httpx.Response(200, json={"traces": [{"traceID": TRACE_ID}]} if request.url.path == "/api/search" else payload)

    result = await client_for(handler).query_traces_result("frontend", start=START.isoformat(), end=END.isoformat())
    assert len(result.traces[0]["batches"]) == 2
    for batch in payload["batches"]:
        batch["resource"]["attributes"][1]["value"]["stringValue"] = "another-namespace"
    result = await client_for(handler).query_traces_result("frontend", start=START.isoformat(), end=END.isoformat())
    assert result.traces == ()
    assert result.unavailable_reason == "trace_scope_mismatch"


@pytest.mark.parametrize("response,reason", [
    (httpx.Response(503), "trace_http_status_503"),
    (httpx.Response(200, content=b"broken"), "trace_invalid_json"),
    (httpx.Response(200, json={"traces": {}}), "trace_malformed_payload"),
    (httpx.Response(200, json={"traces": [{"traceID": "../../secret"}]}), "trace_invalid_id"),
])
@pytest.mark.asyncio
async def test_search_errors_are_explicit(response, reason):
    result = await client_for(lambda _: response).query_traces_result("frontend")
    assert result.unavailable_reason == reason and result.traces == ()


@pytest.mark.asyncio
async def test_fetch_failure_is_explicit_and_empty_search_is_not_failure():
    def handler(request):
        if request.url.path == "/api/search":
            return httpx.Response(200, json={"traces": [{"traceID": TRACE_ID}]})
        raise httpx.ReadTimeout("timeout", request=request)

    assert (await client_for(handler).query_traces_result("frontend")).unavailable_reason == "trace_timeout"
    result = await client_for(lambda _: httpx.Response(200, json={"traces": []})).query_traces_result("frontend")
    assert result.unavailable_reason is None and result.traces == ()


@pytest.mark.parametrize("start,end", [("bad-date", END.isoformat()), (END.isoformat(), START.isoformat()),
                                       ("2026-10-15T03:00:00", END.isoformat())])
@pytest.mark.asyncio
async def test_invalid_windows_do_not_query(start, end):
    def handler(_):
        pytest.fail("invalid range reached network")
    assert (await client_for(handler).query_traces_result("frontend", start=start, end=end)).unavailable_reason == "trace_invalid_time_range"


def test_tempo_scope_is_required_by_config():
    document = source().model_dump(mode="json")
    del document["trace_endpoints"][NAMESPACE]["application_id"]
    with pytest.raises(ValidationError, match="application_id"):
        TelemetrySource.model_validate(document)


@pytest.mark.parametrize("short", ["1", "8c380210b230c55", "6d3b8efbe5828da8"])
def test_search_trace_ids_without_leading_zeroes_are_normalized(short):
    from k8s_incident_agent.telemetry.tempo import _hex_id
    assert _hex_id(short, 16) == short.zfill(32)


@pytest.mark.asyncio
async def test_service_alias_is_used_in_search_and_validated_in_response():
    payload = trace_payload()
    for batch in payload["batches"]:
        for attr in batch["resource"]["attributes"]:
            if attr["key"] == "service.name":
                attr["value"]["stringValue"] = "nginx-web-server"
            elif attr["key"] == "cloud.application":
                attr["value"]["stringValue"] = "social-network"
            elif attr["key"] == "service.namespace":
                attr["value"]["stringValue"] = "test-social-network"

    def handler(request):
        if request.url.path == "/api/search":
            assert 'resource.service.name = "nginx-thrift" || resource.service.name = "nginx-web-server"' in request.url.params["q"]
            return httpx.Response(200, json={"traces": [{"traceID": "1"}]})
        assert request.url.path.endswith(TRACE_ID)
        return httpx.Response(200, json=payload)

    document = source().model_dump(mode="json")
    document["trace_endpoints"] = {"test-social-network": {
        "backend": "tempo", "url": "http://tempo:3200", "application_id": "social-network", "environment": "benchmark",
    }}
    client = TargetTelemetryClient(TelemetrySource.model_validate(document), namespace="test-social-network", transport=httpx.MockTransport(handler))
    result = await client.query_traces_result("nginx-thrift", start=START.isoformat(), end=END.isoformat())
    assert len(result.traces) == 1 and result.unavailable_reason is None


def test_parser_preserves_kind_time_error_and_backend_then_rejects_wrong_scope():
    payload = trace_payload()
    spans = parse_tempo_traces(payload, resolver())
    assert len(spans) == 2
    child = next(s for s in spans if s.service.service_name == "geo")
    assert child.started_at == AT and child.duration_ms == 10
    assert child.kind == "server" and child.error and child.source == "tempo"
    edges = extract_trace_edges(spans + spans)
    assert len(edges) == 1 and edges[0].source == "tempo" and edges[0].call_count == 1
    assert edges[0].evidence_ids == tuple(sorted(s.evidence_id for s in spans))
    graph = TopologyBuilder().merge(edges, reference_time=END)
    assert len(graph.traversable_edges) == 1
    internal = tuple(replace(s, kind="internal") for s in spans)
    assert extract_trace_edges(internal) == ()
    foreign = tuple(replace(s, service=replace(s.service, namespace="elsewhere")) if s.parent_span_id else s for s in spans)
    assert extract_trace_edges(foreign) == ()
    assert parse_tempo_traces(payload, CanonicalIdentityResolver(target_id="other", environment="benchmark", namespace=NAMESPACE, service_names=("frontend", "geo"))) == ()


@pytest.mark.parametrize("field,value", [("traceId", "00000000000000000000000000000002"),
                                         ("spanId", "invalid"), ("endTimeUnixNano", "-1"),
                                         ("kind", {}), ("status", [])])
def test_parser_skips_malformed_spans(field, value):
    payload = trace_payload()
    payload["batches"][1]["scopeSpans"][0]["spans"][0][field] = value
    if field == "status" and value == []:
        value.append("bad")
    assert len(parse_otlp_trace(payload, TRACE_ID)) == 1


@pytest.mark.asyncio
async def test_routed_tempo_provider_builds_snapshot_and_citable_graph():
    from k8s_incident_agent.lab.application_catalog import load_configured_application_catalog
    catalog = load_configured_application_catalog()
    catalog.telemetry_sources = TelemetrySourceCatalog((source(),))

    def handler(request):
        return httpx.Response(200, json={"traces": [{"traceID": TRACE_ID}]} if request.url.path == "/api/search" else trace_payload())

    scope = IncidentScope("hotel-reservation", "benchmark", NAMESPACE, "frontend")
    provider = TargetTraceProvider(catalog, transport=httpx.MockTransport(handler))
    batch = await provider.query(scope, START, END)
    assert batch.unavailable_reason is None and len(batch.spans) == 2
    assert (await provider.query(replace(scope, environment="production"), START, END)).unavailable_reason == "trace_endpoint_not_configured"
    alert = SimpleNamespace(id="alert", labels={"target_id": scope.target_id, "namespace": NAMESPACE},
                            service="frontend", environment="benchmark")
    bundle = EvidenceBundle(alert_id="alert", window={"start": START.isoformat(), "end": END.isoformat()}, items=[])
    snapshot = await build_incident_snapshot(alert, bundle, provider, None, GalaConfig())
    assert len(snapshot.traces) == 2
    assert len(TopologyBuilder().build(snapshot).traversable_edges) == 1


@pytest.mark.asyncio
async def test_tempo_summary_snapshot_keeps_real_start_kind_and_scope():
    def handler(request):
        return httpx.Response(200, json={"traces": [{"traceID": TRACE_ID}]} if request.url.path == "/api/search" else trace_payload())
    items = await TempoEvidenceClient("http://tempo", transport=httpx.MockTransport(handler)).collect(
        "frontend", START, END, scope={"application_id": "hotel-reservation", "environment": "benchmark", "namespace": NAMESPACE},
    )
    bundle = EvidenceBundle(alert_id="alert", window={"start": START.isoformat(), "end": END.isoformat()}, items=items)
    alert = SimpleNamespace(id="alert", labels={"target_id": "hotel-reservation", "namespace": NAMESPACE}, service="frontend", environment="benchmark")
    from k8s_incident_agent.rca.service_registry import load_configured_service_registry
    snapshot = await build_incident_snapshot(alert, bundle, None, load_configured_service_registry(), GalaConfig())
    assert all(s.started_at == AT and s.source == "tempo" and s.kind == "server" for s in snapshot.traces)
    assert len(TopologyBuilder().build(snapshot).traversable_edges) == 1
    alert.environment = "production"
    assert (await build_incident_snapshot(alert, bundle, None, None, GalaConfig())).traces == ()


@pytest.mark.asyncio
async def test_tempo_catalog_selects_raw_provider_and_cloud_edges_keep_provenance(monkeypatch):
    from pathlib import Path
    from k8s_incident_agent.cloud_topology.catalog import load_cloud_catalog
    from k8s_incident_agent.cloud_topology.traces import TraceCloudProvider
    from k8s_incident_agent.platform_kernel.config import settings

    path = Path(__file__).resolve().parents[3] / "config/lab/telemetry_sources.yaml"
    monkeypatch.setattr(settings, "TELEMETRY_SOURCES_PATH", str(path))
    catalog = load_cloud_catalog()
    scope = catalog.resolve_scope("hotel-reservation", "benchmark", NAMESPACE)
    assert catalog.routing(scope)["calls_provider"] == "tempo"

    def handler(request):
        if request.url.path == "/api/search":
            service = 'resource.service.name = "frontend"' in request.url.params["q"]
            return httpx.Response(200, json={"traces": [{"traceID": TRACE_ID}] if service else []})
        return httpx.Response(200, json=trace_payload())

    factory = lambda _: client_for(handler)
    result = await TraceCloudProvider(catalog, factory).collect(scope, START, END)
    assert result.status.state == "available"
    assert len(result.edges) == 1
    edge = result.edges[0]
    assert edge.provider == "tempo"
    assert edge.metrics["requests"].value == 1/31
    assert edge.causal_claim_allowed and edge.propagates_failure
    assert all(e.startswith("tempo:") for e in edge.evidence_refs)


@pytest.mark.asyncio
async def test_real_collector_routes_alert_to_scoped_tempo_endpoint(monkeypatch):
    from pathlib import Path
    from k8s_incident_agent.platform_kernel.config import settings

    monkeypatch.setattr(settings, "TELEMETRY_SOURCES_PATH", str(Path(__file__).resolve().parents[3] / "config/lab/telemetry_sources.yaml"))

    def handler(request):
        assert request.url.host == "tempo"
        if request.url.path == "/api/search":
            assert f'resource.service.namespace = "{NAMESPACE}"' in request.url.params["q"]
            return httpx.Response(200, json={"traces": [{"traceID": TRACE_ID}]})
        return httpx.Response(200, json=trace_payload())

    client = TempoEvidenceClient("http://wrong-source", transport=httpx.MockTransport(handler))
    alert = SimpleNamespace(service="frontend", environment="benchmark", labels={"namespace": NAMESPACE, "telemetry_source": "aiopslab-cluster"})
    assert len(await client.collect_for_alert(alert, START, END)) == 1
    del alert.labels["telemetry_source"]
    assert len(await client.collect_for_alert(alert, START, END)) == 1
    result = await client.query(IncidentScope("hotel-reservation", "benchmark", NAMESPACE, "frontend"), START, END)
    assert len(result.spans) == 2
    alert.environment = "production"
    with pytest.raises(ValueError, match="trace_scope_mismatch"):
        await client.collect_for_alert(alert, START, END)


@pytest.mark.asyncio
async def test_local_alert_without_scope_labels_keeps_catalog_identity_in_snapshot():
    from k8s_incident_agent.rca.service_registry import load_configured_service_registry

    payload = trace_payload()
    for batch, service in zip(payload["batches"], ("k8s-incident-agent-api", "sample-service")):
        for attr in batch["resource"]["attributes"]:
            attr["value"]["stringValue"] = {
                "service.name": service, "service.namespace": "development",
                "cloud.application": "k8s-incident-agent-local", "deployment.environment": "development",
            }[attr["key"]]

    def handler(request):
        return httpx.Response(200, json={"traces": [{"traceID": TRACE_ID}]} if request.url.path == "/api/search" else payload)

    alert = SimpleNamespace(id="local", service="sample-service", environment="development", labels={})
    items = await TempoEvidenceClient(transport=httpx.MockTransport(handler)).collect_for_alert(alert, START, END)
    bundle = EvidenceBundle(alert_id="local", window={"start": START.isoformat(), "end": END.isoformat()}, items=items)
    snapshot = await build_incident_snapshot(alert, bundle, None, load_configured_service_registry(), GalaConfig())
    assert snapshot.target_id == "k8s-incident-agent-local" and snapshot.namespace == "development"
    assert len(snapshot.traces) == 2
    assert len(TopologyBuilder().build(snapshot).traversable_edges) == 1


@pytest.mark.asyncio
async def test_evidence_ids_distinguish_legacy_traces_with_same_high_half():
    other = "00000000000000000000000000000002"

    def handler(request):
        if request.url.path == "/api/search":
            return httpx.Response(200, json={"traces": [{"traceID": TRACE_ID}, {"traceID": other}]})
        payload = trace_payload()
        trace_id = request.url.path.rsplit("/", 1)[1]
        for batch in payload["batches"]:
            batch["scopeSpans"][0]["spans"][0]["traceId"] = trace_id
        return httpx.Response(200, json=payload)

    items = await TempoEvidenceClient("http://tempo", transport=httpx.MockTransport(handler)).collect("frontend", START, END)
    assert len({item.id for item in items}) == 2
