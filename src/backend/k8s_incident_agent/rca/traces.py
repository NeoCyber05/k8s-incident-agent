"""Trace evidence from Grafana Tempo for IT-service RCA.

Search for error or slow traces of the alerting service inside the evidence
window, fetch a bounded number of them, and summarise each as one TRACE
evidence item whose excerpt lists the failing/slow spans. The deepest error
span (an error span without an error child) is marked ROOT-ERROR so the model
can cite where the failure originated rather than its callers.
"""

from __future__ import annotations

import hashlib
from dataclasses import asdict
from datetime import datetime

import httpx

from k8s_incident_agent.telemetry.tempo import SpanSummary, TempoClient, parse_otlp_trace
from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.rca.evidence import EvidenceItem, redact_sensitive_text, sanitize_identifier

MAX_TRACE_EXCERPT_BYTES = 2048
MAX_SPAN_LINES = 8


def summarize_trace(spans: list[SpanSummary], slow_ms: int = 500) -> str:
    error_parents = {span.parent_span_id for span in spans if span.error}
    root_errors = {span.span_id for span in spans if span.error and span.span_id not in error_parents}
    ordered = sorted(spans, key=lambda s: (s.span_id not in root_errors, not s.error, -s.duration_ms))
    total = max((s.duration_ms for s in spans), default=0.0)
    lines = [f"trace {spans[0].trace_id if spans else '?'} · {len(spans)} span(s) · {total:.0f}ms"]
    for span in ordered[:MAX_SPAN_LINES]:
        if span.span_id in root_errors:
            tag = "ROOT-ERROR"
        elif span.error:
            tag = "ERROR"
        elif span.duration_ms > slow_ms:
            tag = "SLOW"
        else:
            tag = "OK"
        message = f" — {span.status_message}" if span.status_message else ""
        lines.append(f"[{tag}] {span.service} {span.name} {span.duration_ms:.0f}ms{message}")
    return "\n".join(lines)


class TempoEvidenceClient:
    def __init__(
        self,
        base_url: str | None = None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        max_traces: int = 3,
        slow_ms: int = 500,
        timeout_seconds: float = 5.0,
    ) -> None:
        self.base_url = (base_url or settings.TEMPO_URL).rstrip("/")
        self.transport = transport
        self.max_traces = max_traces
        self.slow_ms = slow_ms
        self.timeout_seconds = timeout_seconds

    async def query(self, scope, start: datetime, end: datetime):
        from k8s_incident_agent.agent.gala.providers import TargetTraceProvider

        return await TargetTraceProvider(transport=self.transport).query(scope, start, end)

    async def collect(self, service: str, start: datetime, end: datetime, *, scope=None) -> list[EvidenceItem]:
        svc = sanitize_identifier(service)
        query = '{ resource.service.name = "%s" && (status = error || duration > %dms) }' % (svc, self.slow_ms)
        traces = await TempoClient(
            self.base_url, transport=self.transport, timeout_seconds=self.timeout_seconds,
        ).search(svc, start, end, limit=self.max_traces, slow_ms=self.slow_ms, **(scope or {}))
        items: list[EvidenceItem] = []
        for payload in traces:
            trace_id = payload["traceID"]
            spans = parse_otlp_trace(payload, trace_id)
            excerpt = redact_sensitive_text(summarize_trace(spans, self.slow_ms)).encode()[:MAX_TRACE_EXCERPT_BYTES].decode(
                errors="ignore"
            )
            items.append(
                EvidenceItem(
                    id=f"ev-trace-{svc}-{trace_id}",
                    type="TRACE",
                    query_template_id="tempo_error_or_slow_traces",
                    parameters={"service": svc, "trace_id": trace_id, "query": query, **(scope or {})},
                    time_range={"start": start.isoformat(), "end": end.isoformat()},
                    checksum=hashlib.sha256(excerpt.encode()).hexdigest(),
                    redacted_excerpt=excerpt,
                    parsed=[{**asdict(span), "started_at": span.started_at.isoformat(), "source": "tempo"} for span in spans[:20]],
                )
            )
        return items

    async def collect_for_alert(self, alert, start: datetime, end: datetime) -> list[EvidenceItem]:
        from k8s_incident_agent.lab.application_catalog import load_configured_application_catalog
        from k8s_incident_agent.rca.service_registry import load_configured_service_registry

        registry = load_configured_service_registry()
        context = registry.resolve(
            alert.service, alert.environment, alert.labels,
        )
        catalog = load_configured_application_catalog()
        source_id = alert.labels.get("telemetry_source")
        if not source_id:
            applications = {app.application_id: app for app in catalog.list_applications()}
            descriptor = applications.get(context.application_id)
            if descriptor is not None:
                source_id = descriptor.telemetry_source
            elif context.application_id == "k8s-incident-agent-local":
                source_id = "vietops-local"
            else:
                raise ValueError("trace_endpoint_not_configured")
        source = catalog.telemetry_sources.get(source_id)
        namespace = alert.labels.get("namespace") or context.metadata.get("namespace")
        # Local applications also have a catalogue-owned namespace.
        if not namespace:
            app = registry.applications.get(context.application_id)
            if app and len(app.namespaces) == 1:
                namespace = app.namespaces[0]
        endpoint = source.trace_endpoints.get(namespace)
        if endpoint is None or endpoint.backend != "tempo":
            raise ValueError("trace_endpoint_not_configured")
        if (endpoint.application_id, endpoint.environment) != (context.application_id, alert.environment):
            raise ValueError("trace_scope_mismatch")
        return await TempoEvidenceClient(
            str(endpoint.url), transport=self.transport, max_traces=self.max_traces,
            slow_ms=self.slow_ms, timeout_seconds=self.timeout_seconds,
        ).collect(alert.service, start, end, scope={
            "application_id": endpoint.application_id, "environment": endpoint.environment,
            "namespace": namespace,
            "service_aliases": next((s.aliases for s in registry.applications[context.application_id].services if s.matches(alert.service)), ()),
        })
