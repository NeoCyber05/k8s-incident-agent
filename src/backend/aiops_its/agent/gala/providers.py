"""Adapters and parsers for external GALA+ telemetry providers."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Protocol, runtime_checkable

from .identity import CanonicalIdentityResolver
from .models import EdgeObservation, IncidentScope, TraceSpan


_UTC_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def _nonblank_text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    normalized = value.strip()
    return normalized or None


def _error_tag(tags: list[Any]) -> bool:
    for tag in tags:
        if not isinstance(tag, Mapping) or tag.get("key") != "error":
            continue
        value = tag.get("value")
        if value is True or (isinstance(value, str) and value.strip().casefold() == "true"):
            return True
    return False


def parse_jaeger_traces(
    payload: Any,
    resolver: CanonicalIdentityResolver,
) -> tuple[TraceSpan, ...]:
    """Convert valid Jaeger spans to target-scoped canonical trace spans.

    Jaeger reports ``startTime`` and ``duration`` in microseconds. Spans whose
    structure or process service identity is unusable are skipped individually.
    """
    if not isinstance(payload, Mapping) or not isinstance(payload.get("data"), list):
        return ()

    parsed: list[TraceSpan] = []
    for trace in payload["data"]:
        if not isinstance(trace, Mapping):
            continue
        trace_id = _nonblank_text(trace.get("traceID"))
        raw_spans = trace.get("spans")
        processes = trace.get("processes")
        if trace_id is None or not isinstance(raw_spans, list) or not isinstance(processes, Mapping):
            continue

        for span in raw_spans:
            if not isinstance(span, Mapping):
                continue

            span_id = _nonblank_text(span.get("spanID"))
            process_id = _nonblank_text(span.get("processID"))
            operation = _nonblank_text(span.get("operationName"))
            raw_span_trace_id = span.get("traceID")
            span_trace_id = (
                trace_id
                if raw_span_trace_id is None
                else _nonblank_text(raw_span_trace_id)
            )
            start_time = span.get("startTime")
            duration = span.get("duration")
            tags = span.get("tags", [])
            references = span.get("references", [])

            if (
                span_id is None
                or process_id is None
                or operation is None
                or span_trace_id != trace_id
                or type(start_time) is not int
                or type(duration) is not int
                or duration < 0
                or (tags is not None and not isinstance(tags, list))
                or not isinstance(references, list)
            ):
                continue

            process = processes.get(process_id)
            if not isinstance(process, Mapping):
                continue
            service_name = _nonblank_text(process.get("serviceName"))
            if service_name is None:
                continue
            resolution = resolver.resolve(service_name)
            if resolution.service is None:
                continue

            try:
                started_at = _UTC_EPOCH + timedelta(microseconds=start_time)
                duration_ms = duration / 1_000.0
            except OverflowError:
                continue

            parent_span_id: str | None = None
            for reference in references:
                if not isinstance(reference, Mapping) or reference.get("refType") != "CHILD_OF":
                    continue
                parent_trace_id = reference.get("traceID")
                if parent_trace_id is not None and _nonblank_text(parent_trace_id) != trace_id:
                    continue
                parent_span_id = _nonblank_text(reference.get("spanID"))
                if parent_span_id is not None:
                    break

            parsed.append(
                TraceSpan(
                    trace_id=trace_id,
                    span_id=span_id,
                    parent_span_id=parent_span_id,
                    service=resolution.service,
                    operation=operation,
                    started_at=started_at,
                    duration_ms=duration_ms,
                    error=_error_tag(tags or []),
                    evidence_id=f"jaeger:{trace_id}:{span_id}",
                )
            )

    return tuple(
        sorted(
            parsed,
            key=lambda item: (item.started_at, item.service, item.trace_id, item.span_id),
        )
    )


@dataclass(frozen=True)
class TraceBatch:
    """Bounded batch of parsed traces from a trace provider."""

    spans: tuple[TraceSpan, ...] = ()
    unavailable_reason: str | None = None


@runtime_checkable
class TraceProvider(Protocol):
    """Protocol for fetching trace telemetry within an incident scope."""

    async def query(
        self, scope: IncidentScope, start: datetime, end: datetime
    ) -> TraceBatch | tuple[TraceSpan, ...] | list[TraceSpan]: ...


@runtime_checkable
class TopologyProvider(Protocol):
    """Protocol for querying topology/runtime dependency edges."""

    async def query(
        self, scope: IncidentScope, start: datetime, end: datetime
    ) -> tuple[EdgeObservation, ...]: ...


__all__ = [
    "TopologyProvider",
    "TraceBatch",
    "TraceProvider",
    "parse_jaeger_traces",
]
