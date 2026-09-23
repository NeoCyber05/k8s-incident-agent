from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from pydantic import ValidationError

from aiops_its.agent.tools.target_telemetry import QueryTargetTracesTool
from aiops_its.lab.application_catalog import TelemetrySource, TelemetrySourceCatalog
from aiops_its.targets.models import OperationalTargetContext
from aiops_its.targets.resolver import OperationalTargetResolver
from aiops_its.targets.telemetry import TargetTelemetryClient, TelemetryAdapterFactory


@pytest.mark.asyncio
async def test_query_traces_calls_configured_jaeger_endpoint() -> None:
    seen: dict[str, str] = {}
    expected_trace = {"traceID": "trace-1", "spans": [], "processes": {}}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        return httpx.Response(200, json={"data": [expected_trace]})

    source = SimpleNamespace(
        source_id="test-source",
        trace_endpoints={
            "test-hotel-reservation": SimpleNamespace(
                backend="jaeger", url="http://jaeger:16686"
            )
        },
    )
    client = TargetTelemetryClient(
        source=source,
        namespace="test-hotel-reservation",
        transport=httpx.MockTransport(handler),
    )

    traces = await client.query_traces(
        "frontend", start="1000000", end="2000000", limit=20
    )

    assert seen.get("url") is not None, "configured Jaeger endpoint was not queried"
    request_url = httpx.URL(seen["url"])
    assert request_url.path == "/api/traces"
    assert request_url.params["service"] == "frontend"
    assert request_url.params["start"] == "1000000"
    assert request_url.params["end"] == "2000000"
    assert request_url.params["limit"] == "20"
    assert "operation" not in request_url.params
    assert traces == [expected_trace]


def _source(trace_endpoints: dict[str, object] | None = None) -> TelemetrySource:
    return TelemetrySource.model_validate(
        {
            "source_id": "test-source",
            "prometheus_url": "http://prometheus:9090",
            "alertmanager_url": "http://alertmanager:9093",
            "loki_url": "http://loki:3100",
            "trace_endpoints": trace_endpoints or {},
        }
    )


@pytest.mark.asyncio
async def test_query_traces_sends_operation_and_caps_limit() -> None:
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(dict(request.url.params))
        return httpx.Response(
            200,
            json={"data": [{"traceID": f"trace-{index}"} for index in range(105)]},
        )

    client = TargetTelemetryClient(
        source=_source({"test-hotel-reservation": {
            "backend": "jaeger",
            "url": "http://jaeger:16686",
        }}),
        namespace="test-hotel-reservation",
        transport=httpx.MockTransport(handler),
    )

    traces = await client.query_traces(
        "frontend", operation="GET /hotels", start="1000000", end="2000000", limit=500
    )

    assert seen == {
        "service": "frontend",
        "operation": "GET /hotels",
        "start": "1000000",
        "end": "2000000",
        "limit": "100",
    }
    assert len(traces) == 100


def test_telemetry_factory_caches_clients_by_source_and_namespace() -> None:
    source = _source(
        {
            "namespace-a": {"backend": "jaeger", "url": "http://jaeger-a:16686"},
            "namespace-b": {"backend": "jaeger", "url": "http://jaeger-b:16686"},
        }
    )
    other_source = TelemetrySource.model_validate(
        {**source.model_dump(mode="json"), "source_id": "other-source"}
    )
    factory = TelemetryAdapterFactory(TelemetrySourceCatalog((source, other_source)))

    client_a = factory.get_client("test-source", "namespace-a")
    assert factory.get_client("test-source", "namespace-a") is client_a
    client_b = factory.get_client("test-source", "namespace-b")
    client_other_source = factory.get_client("other-source", "namespace-a")

    assert client_b is not client_a
    assert client_other_source is not client_a
    assert client_a.namespace == "namespace-a"
    assert client_b.namespace == "namespace-b"


def test_trace_endpoint_and_namespace_map_are_immutable() -> None:
    source = _source({"namespace-a": {
        "backend": "jaeger",
        "url": "http://jaeger-a:16686",
    }})
    endpoint = source.trace_endpoints["namespace-a"]

    with pytest.raises(ValidationError):
        endpoint.url = "http://other-jaeger:16686"
    with pytest.raises(TypeError, match="immutable"):
        source.trace_endpoints["namespace-b"] = endpoint


@pytest.mark.asyncio
async def test_resolved_target_context_exposes_its_namespace_trace_endpoint() -> None:
    runtime_client = AsyncMock()
    runtime_client.get_application.return_value = {
        "application_id": "hotel-reservation",
        "namespace": "test-hotel-reservation",
        "state": "READY",
    }
    context = await OperationalTargetResolver(runtime_client=runtime_client).resolve(
        "hotel-reservation"
    )

    assert context.trace_endpoint.backend == "jaeger"
    assert str(context.trace_endpoint.url) == "http://host.docker.internal:32003/"
    assert context.telemetry_source.trace_endpoint == context.trace_endpoint
    trace_tool = QueryTargetTracesTool(context)
    assert trace_tool.client.namespace == context.namespace


@pytest.mark.asyncio
async def test_unconfigured_namespace_is_empty_with_explicit_provider_reason() -> None:
    client = TargetTelemetryClient(source=_source(), namespace="not-configured")

    assert await client.query_traces("frontend") == []
    result = await client.query_traces_result("frontend")

    assert result.traces == ()
    assert result.unavailable_reason == "trace_endpoint_not_configured"


@pytest.mark.asyncio
async def test_namespace_without_mapping_does_not_reuse_unscoped_endpoint_ref() -> None:
    requested = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal requested
        requested = True
        return httpx.Response(200, json={"data": [{"traceID": "wrong-namespace"}]})

    source = SimpleNamespace(
        source_id="test-source",
        trace_endpoints={},
        trace_endpoint=SimpleNamespace(backend="jaeger", url="http://jaeger-other:16686"),
    )
    client = TargetTelemetryClient(
        source=source,
        namespace="requested-namespace",
        transport=httpx.MockTransport(handler),
    )

    result = await client.query_traces_result("frontend")

    assert requested is False
    assert result.traces == ()
    assert result.unavailable_reason == "trace_endpoint_not_configured"


@pytest.mark.parametrize(
    ("response", "reason"),
    [
        (httpx.Response(503), "trace_http_status_503"),
        (httpx.Response(200, content=b"not-json"), "trace_invalid_json"),
        (httpx.Response(200, json={"data": {}}), "trace_malformed_payload"),
    ],
)
@pytest.mark.asyncio
async def test_unusable_jaeger_responses_are_reported_unavailable(
    response: httpx.Response,
    reason: str,
) -> None:
    client = TargetTelemetryClient(
        source=_source({"ns": {"backend": "jaeger", "url": "http://jaeger:16686"}}),
        namespace="ns",
        transport=httpx.MockTransport(lambda request: response),
    )

    result = await client.query_traces_result("frontend")

    assert result.traces == ()
    assert result.unavailable_reason == reason


@pytest.mark.asyncio
async def test_jaeger_timeout_is_reported_unavailable() -> None:
    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("Jaeger request timed out", request=request)

    client = TargetTelemetryClient(
        source=_source({"ns": {"backend": "jaeger", "url": "http://jaeger:16686"}}),
        namespace="ns",
        transport=httpx.MockTransport(timeout),
    )

    result = await client.query_traces_result("frontend")

    assert result.traces == ()
    assert result.unavailable_reason == "trace_timeout"


@pytest.mark.asyncio
async def test_trace_tool_surfaces_provider_unavailable_reason() -> None:
    context = OperationalTargetContext(
        target_id="hotel-reservation",
        application_id="hotel-reservation",
        cluster="kind-kind",
        namespace="not-configured",
        frontend_url="http://127.0.0.1:32010",
        telemetry_source_id="test-source",
        service_ids=("frontend",),
        observed_state="READY",
        observed_at="2026-09-23T00:00:00Z",
        target_generation="generation-1",
        allowed_operations=frozenset({"inspect"}),
    )
    client = TargetTelemetryClient(source=_source(), namespace=context.namespace)
    result = await QueryTargetTracesTool(context, client=client).execute(service="frontend")

    assert result.status == "empty"
    assert result.data["unavailable_reason"] == "trace_endpoint_not_configured"
