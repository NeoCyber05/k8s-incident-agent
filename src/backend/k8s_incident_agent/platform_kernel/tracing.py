"""Explicit tracing for local demo traffic; no global HTTP client hooks."""
import os
from opentelemetry.propagate import extract,inject
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import SpanKind,Status,StatusCode

IDENTITY={'cloud.application':'k8s-incident-agent-local','deployment.environment':'development','service.namespace':'development'}


class CloudTracing:
    def __init__(self,tracer_provider=None,*,span_processor=None):
        self.provider=tracer_provider or TracerProvider(resource=Resource.create({'service.name':'k8s-incident-agent-api',**IDENTITY}))
        endpoint=os.getenv('OTEL_EXPORTER_OTLP_ENDPOINT')
        if span_processor is None and endpoint:
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
            span_processor=BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint.rstrip('/')+'/v1/traces',timeout=5))
        if span_processor: self.provider.add_span_processor(span_processor)
        self.tracer=self.provider.get_tracer('k8s_incident_agent.cloud')

    def install(self,app):
        @app.middleware('http')
        async def middleware(request,call_next):
            # Fixed route avoids poll/health traffic and cardinality from IDs.
            if request.url.path!='/api/v1/demo/service/workload': return await call_next(request)
            with self.tracer.start_as_current_span('POST /api/v1/demo/service/workload',context=extract(dict(request.headers)),kind=SpanKind.SERVER,attributes=IDENTITY) as span:
                response=await call_next(request)
                span.set_attribute('http.status_code',response.status_code)
                if response.status_code>=500: span.set_status(Status(StatusCode.ERROR))
                return response

    def shutdown(self): self.provider.shutdown()


async def traced_get(client,url,*,tracer,service_name):
    with tracer.start_as_current_span(service_name+' GET /work',kind=SpanKind.CLIENT,attributes={**IDENTITY,'peer.service':service_name,'http.method':'GET'}) as span:
        headers={}; inject(headers)
        try:
            response=await client.get(url,headers=headers)
            span.set_attribute('http.status_code',response.status_code)
            if response.status_code>=500: span.set_status(Status(StatusCode.ERROR))
            return response
        except Exception:
            # Do not record exception text containing full URL/query credentials.
            span.set_status(Status(StatusCode.ERROR,'HTTP transport failure'))
            raise
