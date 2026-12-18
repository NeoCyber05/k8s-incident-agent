import httpx
import pytest
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind


def test_sample_extracts_upstream_context_and_simulation_is_internal():
    from sample_service.tracing import setup_tracing
    from sample_service.app import create_app
    exporter=InMemorySpanExporter()
    tracer=setup_tracing('sample-service','test',span_processor=SimpleSpanProcessor(exporter))
    with TestClient(create_app(tracer=tracer)) as client:
        client.get('/work',headers={'traceparent':'00-11111111111111111111111111111111-2222222222222222-01'})
    spans=exporter.get_finished_spans()
    server=next(s for s in spans if s.name=='GET /work')
    assert server.context.trace_id==int('1'*32,16)
    assert server.parent.span_id==int('2'*16,16)
    internal=next(s for s in spans if s.name=='db.query')
    assert internal.kind==SpanKind.INTERNAL
    assert 'db.system' not in internal.attributes
    assert server.resource.attributes['service.namespace']=='development'


@pytest.mark.asyncio
async def test_real_http_call_shares_trace_and_does_not_export_url_secrets():
    from k8s_incident_agent.platform_kernel.tracing import CloudTracing,traced_get
    from sample_service.tracing import setup_tracing
    from sample_service.app import create_app
    exporter=InMemorySpanExporter()
    cloud=CloudTracing(span_processor=SimpleSpanProcessor(exporter))
    sample_tracer=setup_tracing('sample-service','development',span_processor=SimpleSpanProcessor(exporter))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(tracer=sample_tracer))) as client:
        await traced_get(client,'http://sample/work?token=secret',tracer=cloud.tracer,service_name='sample-service')
    spans=exporter.get_finished_spans()
    server=next(s for s in spans if s.kind==SpanKind.SERVER)
    caller=next(s for s in spans if s.kind==SpanKind.CLIENT)
    assert server.context.trace_id==caller.context.trace_id
    assert server.parent.span_id==caller.context.span_id
    assert 'secret' not in str(caller.attributes)
    assert caller.resource.attributes['cloud.application']=='k8s-incident-agent-local'
    cloud.shutdown()
