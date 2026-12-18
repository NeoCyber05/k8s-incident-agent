"""OTLP tracing for the sample service (exported to Alloy -> Tempo)."""

from __future__ import annotations

import os

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import SpanProcessor, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor


def setup_tracing(
    service_name: str, environment: str, *, span_processor: SpanProcessor | None = None
) -> trace.Tracer:
    provider = TracerProvider(
        resource=Resource.create({"service.name": service_name, "deployment.environment": environment,
                                  "service.namespace": "development", "cloud.application": "k8s-incident-agent-local"})
    )
    if span_processor is None:
        endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT")
        if endpoint:
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

            span_processor = BatchSpanProcessor(OTLPSpanExporter(endpoint=f"{endpoint.rstrip('/')}/v1/traces"))
    if span_processor is not None:
        provider.add_span_processor(span_processor)
    return provider.get_tracer("sample_service")
