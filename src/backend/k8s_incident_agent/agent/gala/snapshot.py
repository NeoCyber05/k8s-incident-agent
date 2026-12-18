"""Immutable incident snapshot assembly and derived evidence item factory."""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any

from k8s_incident_agent.alerts.domain import AlertRecord
from k8s_incident_agent.rca.evidence import (
    EvidenceBundle,
    EvidenceItem,
    _redact_semantic,
    redact_sensitive_text,
)

from .config import GalaConfig
from .identity import CanonicalIdentityResolver
from .models import (
    EdgeObservation,
    IncidentScope,
    IncidentSnapshot,
    LogRecord,
    MetricPoint,
    MetricSeries,
    ServiceKey,
    TraceSpan,
)
from .providers import TopologyProvider, TraceBatch, TraceProvider, parse_tempo_traces

_VOLATILE_KEYS = frozenset({
    "timestamp",
    "observed_at",
    "freshness",
    "evidence_id",
    "snapshot_id",
    "started_at",
})


def _parse_dt(val: Any) -> datetime:
    if isinstance(val, datetime):
        return val if val.tzinfo is not None else val.replace(tzinfo=timezone.utc)
    if isinstance(val, (int, float)):
        return datetime.fromtimestamp(float(val), tz=timezone.utc)
    if isinstance(val, str):
        cleaned = val.replace("Z", "+00:00")
        try:
            return datetime.fromisoformat(cleaned)
        except ValueError:
            try:
                return datetime.fromtimestamp(float(val), tz=timezone.utc)
            except ValueError:
                pass
    return datetime.now(timezone.utc)


def _strip_volatile(obj: Any) -> Any:
    if isinstance(obj, Mapping):
        return {
            str(k): _strip_volatile(v)
            for k, v in sorted(obj.items(), key=lambda pair: str(pair[0]))
            if str(k) not in _VOLATILE_KEYS
        }
    if isinstance(obj, (list, tuple)):
        return [_strip_volatile(x) for x in obj]
    if isinstance(obj, float):
        if not math.isfinite(obj):
            return 0.0
        return round(obj, 8)
    return obj


def _normalize_dict(item: Any) -> dict[str, Any]:
    if isinstance(item, Mapping):
        return {str(k): v for k, v in item.items()}
    if hasattr(item, "model_dump"):
        return item.model_dump(mode="json")
    if hasattr(item, "__dict__"):
        return {str(k): v for k, v in item.__dict__.items()}
    return {"data": item}


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str)


def compute_content_digest(payload: Any) -> str:
    """Compute deterministic SHA-256 digest of payload excluding volatile fields."""
    normalized = _strip_volatile(payload)
    canonical = _canonical_json(normalized)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def derived_evidence_item(
    kind: str,
    snapshot: IncidentSnapshot,
    payload: Any,
    *,
    parameters: Mapping[str, Any] | None = None,
    metadata: Mapping[str, Any] | None = None,
    freshness: datetime | None = None,
) -> EvidenceItem:
    """Create a persistent, deterministic EvidenceItem derived during GALA+ stages."""
    if isinstance(payload, (list, tuple)):
        parsed: list[dict[str, Any]] = [_normalize_dict(x) for x in payload]
    elif isinstance(payload, Mapping):
        parsed = [_normalize_dict(payload)]
    else:
        parsed = [{"data": str(payload)}]

    safe_parsed = _redact_semantic(parsed)
    if isinstance(safe_parsed, list):
        parsed = [p if isinstance(p, dict) else {"data": p} for p in safe_parsed]
    elif isinstance(safe_parsed, dict):
        parsed = [safe_parsed]

    content_digest = compute_content_digest(parsed)
    stable_scope = f"{snapshot.target_id}:{snapshot.environment}:{snapshot.namespace}:{kind.lower()}"
    id_source = f"{stable_scope}:{content_digest}".encode("utf-8")
    evidence_id = f"ev-gala-{kind.lower()}-{hashlib.sha256(id_source).hexdigest()[:24]}"

    raw_excerpt = json.dumps(parsed, indent=2, sort_keys=True, default=str)
    redacted_excerpt = redact_sensitive_text(raw_excerpt)
    checksum = hashlib.sha256(redacted_excerpt.encode("utf-8")).hexdigest()

    meta = dict(metadata or {})
    meta["content_digest"] = content_digest

    params = {
        "target_id": snapshot.target_id,
        "environment": snapshot.environment,
        "namespace": snapshot.namespace,
        "snapshot_id": snapshot.snapshot_id,
        **(parameters or {}),
    }

    time_range = {
        "start": snapshot.window_start.isoformat(),
        "end": snapshot.window_end.isoformat(),
    }

    return EvidenceItem(
        id=evidence_id,
        type=kind.upper(),
        query_template_id=f"gala.{kind.lower()}.v1",
        parameters=params,
        time_range=time_range,
        checksum=checksum,
        redacted_excerpt=redacted_excerpt,
        freshness=freshness or datetime.now(timezone.utc),
        parsed=parsed,
        metadata=meta,
    )


async def build_incident_snapshot(
    alert: AlertRecord | Any,
    bundle: EvidenceBundle,
    trace_provider: TraceProvider | None,
    service_registry: Any | None,
    config: GalaConfig,
    topology_provider: TopologyProvider | None = None,
) -> IncidentSnapshot:
    """Freeze incident telemetry into an immutable, provenance-aware snapshot."""
    alert_labels = getattr(alert, "labels", None) or {}
    context = service_registry.resolve(
        getattr(alert, "service", ""), getattr(alert, "environment", "production"), alert_labels,
    ) if service_registry is not None and hasattr(service_registry, "resolve") else None
    application = service_registry.applications.get(context.application_id) if context is not None else None
    target_id = (
        alert_labels.get("target_id")
        or alert_labels.get("target")
        or alert_labels.get("application")
        or (context.application_id if context is not None and context.resolved else None)
        or getattr(alert, "service", "unknown-target")
    )
    environment = (
        getattr(alert, "environment", None)
        or alert_labels.get("environment")
        or "production"
    )
    namespace = (
        alert_labels.get("namespace")
        or alert_labels.get("kubernetes_namespace")
        or (application.namespaces[0] if application is not None and len(application.namespaces) == 1 else None)
        or "default"
    )

    window = bundle.window or {}
    if "start" in window and "end" in window:
        window_start = _parse_dt(window["start"])
        window_end = _parse_dt(window["end"])
    else:
        starts_at = getattr(alert, "starts_at", None) or datetime.now(timezone.utc)
        ends_at = getattr(alert, "ends_at", None) or starts_at
        window_start = starts_at
        window_end = ends_at

    # Build known service names and aliases from service registry
    known_services: set[str] = set()
    known_aliases: dict[str, str] = {}
    if service_registry is not None and hasattr(service_registry, "applications"):
        for app in service_registry.applications.values():
            if (
                app.application_id == target_id
                or namespace in getattr(app, "namespaces", ())
                or not getattr(app, "namespaces", ())
            ):
                for s in getattr(app, "services", ()):
                    known_services.add(s.service_id)
                    for alias in getattr(s, "aliases", ()):
                        known_aliases[alias] = s.service_id

    alert_service = getattr(alert, "service", None)
    if alert_service:
        known_services.add(alert_service)

    for item in bundle.items:
        s = item.parameters.get("service")
        if s:
            known_services.add(str(s))

    resolver = CanonicalIdentityResolver(
        target_id=target_id,
        environment=environment,
        namespace=namespace,
        service_names=tuple(sorted(known_services)),
        aliases=known_aliases,
    )

    # 1. Parse Metric series from bundle items
    parsed_metrics: list[MetricSeries] = []
    for item in bundle.items:
        if item.type != "METRIC" or not isinstance(item.parsed, list):
            continue
        for idx, entry in enumerate(item.parsed):
            if not isinstance(entry, Mapping):
                continue
            labels_map = entry.get("labels", {})
            if not isinstance(labels_map, Mapping):
                labels_map = {}
            metric_name = (
                str(labels_map.get("__name__") or "")
                or str(item.parameters.get("metric_name") or "")
                or str(item.query_template_id)
            )
            svc_name = (
                str(labels_map.get("service") or "")
                or str(labels_map.get("app") or "")
                or str(item.parameters.get("service") or "")
                or str(alert_service or "unknown-service")
            )
            res = resolver.resolve(svc_name)
            svc_key = res.service if res.service is not None else ServiceKey(target_id, environment, namespace, svc_name)

            raw_values = entry.get("values", [])
            points: list[MetricPoint] = []
            if isinstance(raw_values, list):
                for pt in raw_values:
                    if isinstance(pt, Mapping) and "timestamp" in pt and "value" in pt:
                        try:
                            val = float(pt["value"])
                            if math.isfinite(val):
                                points.append(MetricPoint(timestamp=_parse_dt(pt["timestamp"]), value=val))
                        except (TypeError, ValueError):
                            continue

            sorted_labels = tuple(sorted((str(k), str(v)) for k, v in labels_map.items()))
            labels_repr = ",".join(f"{k}={v}" for k, v in sorted_labels)
            series_id = f"{svc_key.service_name}:{metric_name}:{labels_repr or idx}"
            parsed_metrics.append(
                MetricSeries(
                    series_id=series_id,
                    service=svc_key,
                    metric_name=metric_name,
                    labels=sorted_labels,
                    points=tuple(points),
                    evidence_id=item.id,
                )
            )

    # 2. Parse Log records from bundle items
    parsed_logs: list[LogRecord] = []
    for item in bundle.items:
        if item.type != "LOG" or not isinstance(item.parsed, list):
            continue
        for entry in item.parsed:
            if not isinstance(entry, Mapping):
                continue
            svc_name = (
                str(entry.get("service") or "")
                or str(item.parameters.get("service") or "")
                or str(alert_service or "unknown-service")
            )
            res = resolver.resolve(svc_name)
            svc_key = res.service if res.service is not None else ServiceKey(target_id, environment, namespace, svc_name)

            timestamp = _parse_dt(entry.get("timestamp") or window_start)
            severity = str(entry.get("severity") or "INFO")
            message = str(entry.get("message") or "")
            raw_attrs = entry.get("attributes")
            if isinstance(raw_attrs, Mapping):
                labels = tuple(sorted((str(k), str(v)) for k, v in raw_attrs.items()))
            else:
                labels = ()

            parsed_logs.append(
                LogRecord(
                    timestamp=timestamp,
                    service=svc_key,
                    severity=severity,
                    message=message,
                    labels=labels,
                    evidence_id=item.id,
                )
            )

    # 3. Query traces from trace_provider and bundle.items
    parsed_traces: list[TraceSpan] = []
    unavailable_sources = list(bundle.unavailable_sources)
    for item in bundle.items:
        if str(getattr(item, "type", "")).upper() == "TRACE":
            if isinstance(item.parsed, list):
                for entry in item.parsed:
                    if isinstance(entry, Mapping) and ("batches" in entry or "resourceSpans" in entry):
                        parsed_traces.extend(parse_tempo_traces(entry, resolver))
                    elif isinstance(entry, Mapping) and "trace_id" in entry:
                        try:
                            if entry.get("source") == "tempo" and (
                                entry.get("application_id"), entry.get("environment"), entry.get("namespace"),
                            ) != (target_id, environment, namespace):
                                continue
                            started = _parse_dt(entry.get("started_at") or window_start)
                            svc_name = entry.get("service") or alert_service or "unknown"
                            svc_res = resolver.resolve(str(svc_name))
                            if entry.get("source") == "tempo" and svc_res.service is None:
                                continue
                            svc_key = svc_res.service or ServiceKey(target_id, environment, namespace, str(svc_name))
                            parsed_traces.append(
                                TraceSpan(
                                    trace_id=str(entry["trace_id"]),
                                    span_id=str(entry.get("span_id", "s1")),
                                    parent_span_id=entry.get("parent_span_id"),
                                    service=svc_key,
                                    operation=str(entry.get("operation") or entry.get("name") or "/"),
                                    started_at=started,
                                    duration_ms=float(entry.get("duration_ms", 1.0)),
                                    error=bool(entry.get("error", False)),
                                    evidence_id=item.id,
                                    kind=str(entry.get("kind", "unspecified")),
                                    source=entry.get("source", "tempo"),
                                )
                            )
                        except Exception:
                            pass
            elif isinstance(item.parsed, Mapping):
                if "batches" in item.parsed or "resourceSpans" in item.parsed:
                    parsed_traces.extend(parse_tempo_traces(item.parsed, resolver))

    if trace_provider is not None:
        scope = IncidentScope(
            target_id=target_id,
            environment=environment,
            namespace=namespace,
            service=alert_service,
        )
        try:
            timeout = getattr(config, "llm_timeout_seconds", 30.0)
            res = await asyncio.wait_for(trace_provider.query(scope, window_start, window_end), timeout=timeout)
            if isinstance(res, TraceBatch):
                parsed_traces.extend(res.spans)
                if res.unavailable_reason and res.unavailable_reason not in unavailable_sources:
                    unavailable_sources.append(res.unavailable_reason)
            elif isinstance(res, (list, tuple)):
                parsed_traces.extend(res)
        except Exception:
            if "TRACE_UNAVAILABLE" not in unavailable_sources:
                unavailable_sources.append("TRACE_UNAVAILABLE")

    # 4. Registry dependencies
    registry_dependencies: list[EdgeObservation] = []
    if service_registry is not None and hasattr(service_registry, "applications"):
        for app in service_registry.applications.values():
            if (
                app.application_id == target_id
                or namespace in getattr(app, "namespaces", ())
                or not getattr(app, "namespaces", ())
            ):
                for s in getattr(app, "services", ()):
                    caller_res = resolver.resolve(s.service_id)
                    caller_key = caller_res.service if caller_res.service is not None else ServiceKey(target_id, environment, namespace, s.service_id)
                    for dep in getattr(s, "dependencies", ()):
                        callee_res = resolver.resolve(dep)
                        callee_key = callee_res.service if callee_res.service is not None else ServiceKey(target_id, environment, namespace, dep)
                        registry_dependencies.append(
                            EdgeObservation(
                                caller=caller_key,
                                callee=callee_key,
                                source="registry",
                                observed_at=window_start,
                                call_count=0,
                                error_count=0,
                                latency_ms=(),
                                evidence_ids=(),
                                propagates_failure=False,
                                causal_claim_allowed=False,
                            )
                        )

    # 5. Stable snapshot ID
    alert_id = getattr(alert, "id", "unknown-alert")
    scope_str = f"{target_id}:{environment}:{namespace}:{int(window_start.timestamp())}:{int(window_end.timestamp())}"
    stable_hash = hashlib.sha256(scope_str.encode("utf-8")).hexdigest()[:16]
    snapshot_id = f"snap-{alert_id}-{stable_hash}"

    base_evidence_ids = tuple(sorted(item.id for item in bundle.items if item.id))

    return IncidentSnapshot(
        snapshot_id=snapshot_id,
        alert_id=alert_id,
        target_id=target_id,
        environment=environment,
        namespace=namespace,
        window_start=window_start,
        window_end=window_end,
        tau=None,
        metrics=tuple(parsed_metrics),
        logs=tuple(parsed_logs),
        traces=tuple(parsed_traces),
        registry_dependencies=tuple(registry_dependencies),
        base_evidence_ids=base_evidence_ids,
        unavailable_sources=tuple(sorted(set(unavailable_sources))),
        tau_source=None,
    )


__all__ = [
    "build_incident_snapshot",
    "compute_content_digest",
    "derived_evidence_item",
]
