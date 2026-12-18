"""Bounded Tempo queries and OTLP decoding shared by RCA and target tools."""

from __future__ import annotations

import base64
import binascii
import json
import math
import string
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import httpx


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
    started_at: datetime | None = None
    kind: str = "unspecified"
    application_id: str | None = None
    environment: str | None = None
    namespace: str | None = None


def _hex_id(value: Any, size: int) -> str | None:
    if not isinstance(value, str):
        return None
    if size == 16 and 0 < len(value) < 32 and set(value) <= set(string.hexdigits):
        value = value.zfill(32)
    if len(value) == size * 2 and set(value) <= set(string.hexdigits):
        result = value.lower()
    else:
        try:
            raw = base64.b64decode(value, validate=True)
        except (binascii.Error, ValueError):
            return None
        result = raw.hex() if len(raw) == size else ""
    return result if result and int(result, 16) else None


def resource_attributes(batch: dict[str, Any]) -> dict[str, str]:
    resource = batch.get("resource")
    if not isinstance(resource, dict) or not isinstance(resource.get("attributes"), list):
        return {}
    attributes = {}
    for attr in resource["attributes"]:
        if not isinstance(attr, dict) or not isinstance(attr.get("value"), dict):
            continue
        key, value = attr.get("key"), attr["value"].get("stringValue")
        if isinstance(key, str) and isinstance(value, str):
            # Conflicting identity attributes must never resolve to a scope.
            attributes[key] = value if key not in attributes else ""
    return attributes


def trace_batches(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, dict):
        raise ValueError("trace_malformed_payload")
    batches = payload.get("batches", payload.get("resourceSpans"))
    if not isinstance(batches, list) or not all(isinstance(b, dict) for b in batches):
        raise ValueError("trace_malformed_payload")
    return batches


def parse_otlp_trace(payload: Any, trace_id: str) -> list[SpanSummary]:
    from datetime import timedelta, timezone

    if _hex_id(trace_id, 16) is None:
        return []
    try:
        batches = trace_batches(payload)
    except ValueError:
        return []
    parsed = []
    kinds = {0: "unspecified", 1: "internal", 2: "server", 3: "client", 4: "producer", 5: "consumer"}
    for batch in batches:
        attrs = resource_attributes(batch)
        scopes = batch.get("scopeSpans", batch.get("instrumentationLibrarySpans", []))
        if not isinstance(scopes, list):
            continue
        for scope in scopes:
            if not isinstance(scope, dict) or not isinstance(scope.get("spans"), list):
                continue
            for span in scope["spans"]:
                if not isinstance(span, dict):
                    continue
                span_id = _hex_id(span.get("spanId"), 8)
                if span_id is None or _hex_id(span.get("traceId"), 16) != trace_id:
                    continue
                raw_parent = span.get("parentSpanId")
                parent = _hex_id(raw_parent, 8)
                if raw_parent and not parent and raw_parent not in ("0000000000000000", "AAAAAAAAAAA="):
                    continue
                try:
                    raw_start, raw_end = span["startTimeUnixNano"], span["endTimeUnixNano"]
                    if isinstance(raw_start, bool) or isinstance(raw_end, bool):
                        continue
                    if not all(isinstance(v, (str, int)) for v in (raw_start, raw_end)):
                        continue
                    start, end = int(raw_start), int(raw_end)
                    if start < 0 or end < start:
                        continue
                    started_at = datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=start // 1000)
                    duration = (end - start) / 1_000_000
                    if not math.isfinite(duration):
                        continue
                except (KeyError, TypeError, ValueError, OverflowError):
                    continue
                kind = span.get("kind", 0)
                if isinstance(kind, str):
                    kind = kind.removeprefix("SPAN_KIND_").lower()
                else:
                    kind = kinds.get(kind, "invalid") if type(kind) is int else "invalid"
                status = span.get("status") or {}
                if not isinstance(status, dict) or kind not in kinds.values():
                    continue
                name = span.get("name")
                if not isinstance(name, str) or not name.strip() or not attrs.get("service.name"):
                    continue
                parsed.append(SpanSummary(
                    trace_id, span_id, parent, attrs["service.name"], name, duration,
                    status.get("code") in ("STATUS_CODE_ERROR", 2), str(status.get("message") or ""),
                    started_at, kind, attrs.get("cloud.application"),
                    attrs.get("deployment.environment"), attrs.get("service.namespace"),
                ))
    return parsed


class TempoClient:
    def __init__(self, base_url: str, *, transport=None, timeout_seconds: float = 5.0):
        self.base_url = base_url.rstrip("/")
        self.transport = transport
        self.timeout_seconds = timeout_seconds

    async def search(
        self, service: str, start: datetime, end: datetime, *, limit: int = 20,
        application_id: str | None = None, environment: str | None = None,
        namespace: str | None = None, operation: str | None = None,
        slow_ms: int | None = None,
        service_aliases: tuple[str, ...] = (),
    ) -> tuple[dict[str, Any], ...]:
        limit = min(max(limit, 1), 100)
        identity = {"cloud.application": application_id, "deployment.environment": environment,
                    "service.namespace": namespace}
        names = tuple(dict.fromkeys((service, *service_aliases)))
        service_filter = " || ".join(f"resource.service.name = {json.dumps(name)}" for name in names)
        filters = [f"({service_filter})" if len(names) > 1 else service_filter]
        filters.extend(f"resource.{key} = {json.dumps(value)}" for key, value in identity.items() if value is not None)
        if operation:
            filters.append(f"name = {json.dumps(operation)}")
        if slow_ms is not None:
            filters.append(f"(status = error || duration > {int(slow_ms)}ms)")
        query = "{ " + " && ".join(filters) + " }"
        params = {"q": query, "start": int(start.timestamp()), "end": math.ceil(end.timestamp()), "limit": limit}
        traces = []
        seen = set()
        async with httpx.AsyncClient(timeout=self.timeout_seconds, transport=self.transport) as client:
            search = await client.get(f"{self.base_url}/api/search", params=params)
            search.raise_for_status()
            try:
                hits = search.json()
            except ValueError as exc:
                raise ValueError("trace_invalid_json") from exc
            hits = hits.get("traces", []) if isinstance(hits, dict) else None
            if not isinstance(hits, list) or not all(isinstance(h, dict) for h in hits):
                raise ValueError("trace_malformed_payload")
            for hit in hits[:limit]:
                trace_id = _hex_id(hit.get("traceID"), 16)
                if trace_id is None:
                    raise ValueError("trace_invalid_id")
                if trace_id in seen:
                    continue
                seen.add(trace_id)
                response = await client.get(f"{self.base_url}/api/traces/{trace_id}", headers={"Accept": "application/json"})
                response.raise_for_status()
                try:
                    payload = response.json()
                except ValueError as exc:
                    raise ValueError("trace_invalid_json") from exc
                batches = trace_batches(payload)
                scoped = [b for b in batches if all(resource_attributes(b).get(k) == v for k, v in identity.items() if v is not None)]
                trace = {"traceID": trace_id, "batches": scoped}
                spans = parse_otlp_trace(trace, trace_id)
                if not any(s.service in names and (not operation or s.name == operation)
                           and start <= s.started_at <= end for s in spans):
                    raise ValueError("trace_scope_mismatch")
                traces.append(trace)
        return tuple(traces)
