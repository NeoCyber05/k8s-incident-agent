"""Trace evidence from Grafana Tempo for IT-service RCA.

Search for error or slow traces of the alerting service inside the evidence
window, fetch a bounded number of them, and summarise each as one TRACE
evidence item whose excerpt lists the failing/slow spans. The deepest error
span (an error span without an error child) is marked ROOT-ERROR so the model
can cite where the failure originated rather than its callers.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import string
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any

import httpx

from aiops_its.platform_kernel.config import settings
from aiops_its.rca.evidence import EvidenceItem, redact_sensitive_text, sanitize_identifier

MAX_TRACE_EXCERPT_BYTES = 2048
MAX_SPAN_LINES = 8
_HEX = set(string.hexdigits)


@dataclass(frozen=True)
class SpanSummary:
    trace_id: str
    span_id: str
    parent_span_id: str | None
    service: str
    name: str
    duration_ms: float
    error: bool
    status_message: str


def _hex_id(value: Any, size: int) -> str | None:
    text = str(value or "").strip()
    if not text:
        return None
    if len(text) == size * 2 and set(text) <= _HEX:
        return text.lower()
    try:
        raw = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        return None
    return raw.hex() if len(raw) == size else None


def _service(resource: Any) -> str:
    for attr in (resource or {}).get("attributes") or []:
        if attr.get("key") == "service.name":
            return str((attr.get("value") or {}).get("stringValue") or "unknown")
    return "unknown"


def parse_otlp_trace(payload: Any, trace_id: str) -> list[SpanSummary]:
    spans: list[SpanSummary] = []
    for batch in (payload or {}).get("batches") or []:
        service = _service(batch.get("resource"))
        scopes = batch.get("scopeSpans") or batch.get("instrumentationLibrarySpans") or []
        for scope in scopes:
            for span in scope.get("spans") or []:
                span_id = _hex_id(span.get("spanId"), 8)
                try:
                    start = int(span.get("startTimeUnixNano"))
                    end = int(span.get("endTimeUnixNano"))
                except (TypeError, ValueError):
                    continue
                if span_id is None or end < start:
                    continue
                status = span.get("status") or {}
                spans.append(
                    SpanSummary(
                        trace_id=trace_id,
                        span_id=span_id,
                        parent_span_id=_hex_id(span.get("parentSpanId"), 8),
                        service=service,
                        name=str(span.get("name") or "unknown"),
                        duration_ms=(end - start) / 1_000_000,
                        error=status.get("code") in ("STATUS_CODE_ERROR", 2),
                        status_message=str(status.get("message") or ""),
                    )
                )
    return spans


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

    async def collect(self, service: str, start: datetime, end: datetime) -> list[EvidenceItem]:
        svc = sanitize_identifier(service)
        query = '{ resource.service.name = "%s" && (status = error || duration > %dms) }' % (svc, self.slow_ms)
        kwargs: dict[str, Any] = {"timeout": self.timeout_seconds}
        if self.transport is not None:
            kwargs["transport"] = self.transport
        items: list[EvidenceItem] = []
        async with httpx.AsyncClient(**kwargs) as client:
            search = await client.get(
                f"{self.base_url}/api/search",
                params={"q": query, "start": int(start.timestamp()), "end": int(end.timestamp()), "limit": self.max_traces},
            )
            search.raise_for_status()
            for hit in (search.json().get("traces") or [])[: self.max_traces]:
                trace_id = _hex_id(hit.get("traceID"), 16) or str(hit.get("traceID") or "")
                if not trace_id:
                    continue
                response = await client.get(f"{self.base_url}/api/traces/{trace_id}")
                response.raise_for_status()
                spans = parse_otlp_trace(response.json(), trace_id)
                if not spans:
                    continue
                excerpt = redact_sensitive_text(summarize_trace(spans, self.slow_ms)).encode()[:MAX_TRACE_EXCERPT_BYTES].decode(
                    errors="ignore"
                )
                items.append(
                    EvidenceItem(
                        id=f"ev-trace-{svc}-{trace_id[:16]}",
                        type="TRACE",
                        query_template_id="tempo_error_or_slow_traces",
                        parameters={"service": svc, "trace_id": trace_id, "query": query},
                        time_range={"start": start.isoformat(), "end": end.isoformat()},
                        checksum=hashlib.sha256(excerpt.encode()).hexdigest(),
                        redacted_excerpt=excerpt,
                        parsed=[asdict(span) for span in spans[:20]],
                    )
                )
        return items
