from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
import re
from typing import Any, Callable, Dict, List, Optional
import httpx

from aiops_its.alerts.domain import AlertRecord
from aiops_its.logformats.registry import live_log_profiles
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.observability import get_logger
from aiops_its.rca.log_profiles import (
    LogProfileRegistry,
    configured_log_profiles_path,
    load_log_profiles,
)
from aiops_its.rca.miner import LogPatternAnalyzer
from aiops_its.rca.service_registry import (
    LogBinding,
    MetricQueryRegistry,
    ServiceRegistry,
    SignalFamilyRegistry,
    load_configured_metric_queries,
    load_configured_service_registry,
    load_configured_signal_families,
)
from aiops_its.rca.trace import TraceEventDraft, TraceEventKind, TraceEventStatus

logger = get_logger("aiops_its.rca.evidence")

# Patterns to redact
SENSITIVE_PATTERNS = [
    re.compile(r"(?i)\bbearer\s+[^\s,\"'}]+"),
    re.compile(
        r"(?i)(?:password|secret|token|access[_-]?token|refresh[_-]?token|client[_-]?secret|"
        r"private[_-]?key|authorization|apikey|api[_-]?key)\s*[:=]\s*"
        r"(?:\"[^\"]*\"|'[^']*'|[^,;}]+)"
    ),
]
JSON_QUOTED_SECRET_PATTERN = re.compile(
    r"(?i)([\"'](?:password|secret|token|access[_-]?token|refresh[_-]?token|client[_-]?secret|"
    r"private[_-]?key|authorization|apikey|api[_-]?key)[\"']\s*:\s*[\"'])(?:\\.|[^\"\\])*?([\"'])"
)

MAX_LOG_EXCERPT_BYTES = 2048  # 2 KiB
MAX_TOTAL_LOG_BYTES = 20480  # 20 KiB


def load_configured_log_profiles() -> LogProfileRegistry:
    return load_log_profiles(configured_log_profiles_path())


def sanitize_identifier(value: str) -> str:
    """Strictly sanitize identifier for PromQL/LogQL interpolation."""
    cleaned = re.sub(r"[^a-zA-Z0-9_\-]", "_", value.strip())
    return re.sub(r"_+", "_", cleaned).strip("_")


def _scoped_evidence_id(
    kind: str,
    template_id: str,
    params: Dict[str, Any],
    qualifier: Optional[str] = None,
) -> str:
    """Build a stable ID unique to the service/application/profile scope.

    A single alert may collect the same log intent from several workloads or
    profiles. Template-only IDs would overwrite those observations in one
    RCA run, so the collector identity includes the resolved scope.
    """
    parts = [
        kind,
        str(params.get("application", "unknown-application")),
        str(params.get("service", "unknown-service")),
        str(params.get("environment", "unknown-environment")),
    ]
    if qualifier:
        parts.append(qualifier)
    parts.append(template_id)
    raw = "ev-" + "-".join(filter(None, (sanitize_identifier(part) for part in parts)))
    if len(raw) <= 64:
        return raw
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]
    return f"{raw[:51]}-{digest}"


def redact_sensitive_text(text: str) -> str:
    """Redact sensitive tokens, passwords and secrets."""
    redacted = JSON_QUOTED_SECRET_PATTERN.sub(r"\1[REDACTED]\2", text)
    for pattern in SENSITIVE_PATTERNS:
        redacted = pattern.sub("[REDACTED]", redacted)
    return redacted


def _bounded_utf8(text: str, limit: int, suffix: str = "... [TRUNCATED]") -> str:
    """Keep a text value within a byte limit, including its truncation marker."""
    if len(text.encode("utf-8")) <= limit:
        return text
    suffix_bytes = suffix.encode("utf-8")
    if len(suffix_bytes) >= limit:
        return suffix_bytes[:limit].decode("utf-8", errors="ignore")
    prefix = text.encode("utf-8")[: limit - len(suffix_bytes)].decode("utf-8", errors="ignore")
    return prefix + suffix


def _json_bytes(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=True, separators=(",", ":"), default=str).encode("utf-8"))


def _fit_json_string(value: Any, encoded_limit: int) -> str:
    """Fit a string by characters based on its encoded JSON size."""
    text = str(value or "")
    if _json_bytes(text) <= encoded_limit:
        return text
    suffix = "... [TRUNCATED]"
    if _json_bytes(suffix) > encoded_limit:
        return ""
    low, high = 0, len(text)
    best = suffix
    while low <= high:
        midpoint = (low + high) // 2
        candidate = text[:midpoint] + suffix
        if _json_bytes(candidate) <= encoded_limit:
            best = candidate
            low = midpoint + 1
        else:
            high = midpoint - 1
    return best


_SENSITIVE_ATTRIBUTE_KEY_RE = re.compile(
    r"(?i)(password|secret|token|access[_-]?token|refresh[_-]?token|client[_-]?secret|"
    r"private[_-]?key|authorization|apikey|api[_-]?key)"
)


def _redact_semantic(value: Any, key: Optional[str] = None) -> Any:
    if key and _SENSITIVE_ATTRIBUTE_KEY_RE.search(key):
        return "[REDACTED]"
    if isinstance(value, str):
        return redact_sensitive_text(value)
    if isinstance(value, dict):
        return {str(child_key): _redact_semantic(child_value, str(child_key)) for child_key, child_value in value.items()}
    if isinstance(value, list):
        return [_redact_semantic(child_value) for child_value in value]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return str(value)


def _fit_semantic(canonical: Dict[str, Any]) -> Dict[str, Any]:
    """Bound the persisted semantic representation as well as its excerpt line."""
    safe = _redact_semantic(canonical)
    if _json_bytes(safe) <= MAX_LOG_EXCERPT_BYTES:
        return safe

    # Preserve every canonical key while shrinking values before JSON
    # serialization. This avoids producing invalid JSON by slicing bytes.
    for message_limit in (1024, 768, 512, 256, 128, 64, 32):
        bounded = {
            "timestamp": _fit_json_string(safe.get("timestamp"), 128),
            "severity": _fit_json_string(safe.get("severity") or "INFO", 48),
            "message": _fit_json_string(safe.get("message"), message_limit),
            "event_type": _fit_json_string(safe.get("event_type") or "unknown", 128),
            "service": _fit_json_string(safe.get("service"), 128),
            "environment": _fit_json_string(safe.get("environment"), 128),
            "attributes": {"truncated": True},
        }
        if _json_bytes(bounded) <= MAX_LOG_EXCERPT_BYTES:
            return bounded

    # The fixed canonical keys above are small enough for the configured
    # limit, but retain a final defensive fallback if that limit changes.
    return {
        "timestamp": "",
        "severity": "INFO",
        "message": "[TRUNCATED]",
        "event_type": "unknown",
        "service": "",
        "environment": "",
        "attributes": {"truncated": True},
    }


def _build_bounded_semantic_excerpt(
    parsed_logs: List[Dict[str, Any]],
) -> tuple[str, List[Dict[str, Any]]]:
    lines: List[str] = []
    bounded_logs: List[Dict[str, Any]] = []
    total_bytes = 0
    for canonical in parsed_logs:
        safe = _fit_semantic(canonical)
        line = json.dumps(safe, ensure_ascii=True, sort_keys=True, separators=(",", ":"), default=str)
        line_bytes = len(line.encode("utf-8"))
        separator_bytes = 1 if lines else 0
        if total_bytes + separator_bytes + line_bytes > MAX_TOTAL_LOG_BYTES:
            marker = "... [LOG EXCERPT LIMIT REACHED]"
            marker_bytes = len(marker.encode("utf-8"))
            if total_bytes + (1 if lines else 0) + marker_bytes <= MAX_TOTAL_LOG_BYTES:
                lines.append(marker)
            break
        lines.append(line)
        bounded_logs.append(safe)
        total_bytes += separator_bytes + line_bytes
    return "\n".join(lines), bounded_logs


def _bound_redacted_excerpt(text: Any) -> str:
    source = str(text or "")
    if not source:
        return ""
    lines: List[str] = []
    total_bytes = 0
    for source_line in source.splitlines():
        line = _bounded_utf8(redact_sensitive_text(source_line), MAX_LOG_EXCERPT_BYTES)
        line_bytes = len(line.encode("utf-8"))
        separator_bytes = 1 if lines else 0
        if total_bytes + separator_bytes + line_bytes > MAX_TOTAL_LOG_BYTES:
            marker = "... [LOG EXCERPT LIMIT REACHED]"
            if total_bytes + (1 if lines else 0) + len(marker.encode("utf-8")) <= MAX_TOTAL_LOG_BYTES:
                lines.append(marker)
            break
        lines.append(line)
        total_bytes += separator_bytes + line_bytes
    return "\n".join(lines)


def _sanitize_container(value: Any, depth: int = 0, key: Optional[str] = None) -> Any:
    """Redact and cap collector-controlled metadata before persistence/LLM use."""
    if depth > 4:
        return "[TRUNCATED]"
    if key and _SENSITIVE_ATTRIBUTE_KEY_RE.search(key):
        return "[REDACTED]"
    if isinstance(value, str):
        return _bounded_utf8(redact_sensitive_text(value), 4096)
    if isinstance(value, dict):
        return {
            _bounded_utf8(str(child_key), 128): _sanitize_container(
                child_value, depth + 1, str(child_key)
            )
            for child_key, child_value in list(value.items())[:100]
        }
    if isinstance(value, list):
        return [_sanitize_container(child_value, depth + 1) for child_value in value[:100]]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return str(value)


def sanitize_evidence_item(item: "EvidenceItem") -> "EvidenceItem":
    """Apply evidence limits again at the service boundary.

    Collector implementations are replaceable, so the persistence boundary
    must not rely on the Loki client having enforced these limits.
    """
    original_excerpt = str(item.redacted_excerpt or "")
    pattern_header = ""
    if original_excerpt.startswith("=== PATTERN NOVELTY & SPIKE ANALYSIS ==="):
        header_end = original_excerpt.find("========================================")
        if header_end != -1:
            pattern_header = original_excerpt[: header_end + len("========================================")]

    if str(item.type).upper() == "LOG":
        parsed = [value for value in (item.parsed or []) if isinstance(value, dict)]
        if parsed:
            item.redacted_excerpt, item.parsed = _build_bounded_semantic_excerpt(parsed)
        else:
            item.redacted_excerpt = _bound_redacted_excerpt(item.redacted_excerpt)
            item.parsed = []

        if pattern_header:
            current_content = str(item.redacted_excerpt or "").strip()
            if not current_content.startswith("=== PATTERN NOVELTY & SPIKE ANALYSIS ==="):
                item.redacted_excerpt = f"{pattern_header}\n{current_content}" if current_content else pattern_header
    else:
        item.redacted_excerpt = _bounded_utf8(
            redact_sensitive_text(str(item.redacted_excerpt or "")),
            MAX_TOTAL_LOG_BYTES,
        )
    safe_parameters = _sanitize_container(item.parameters or {})
    safe_metadata = _sanitize_container(item.metadata or {})
    item.parameters = safe_parameters if isinstance(safe_parameters, dict) else {}
    item.metadata = safe_metadata if isinstance(safe_metadata, dict) else {}
    if item.redacted_excerpt != original_excerpt:
        item.checksum = hashlib.sha256(item.redacted_excerpt.encode("utf-8")).hexdigest()
    return item


def _loki_timestamp(value: Any) -> Optional[datetime]:
    try:
        timestamp_ns = int(value)
        return datetime.fromtimestamp(timestamp_ns / 1e9, tz=timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


@dataclass
class EvidenceItem:
    id: str
    type: str  # "METRIC" | "LOG"
    query_template_id: str
    parameters: Dict[str, Any]
    time_range: Dict[str, Any]
    checksum: str
    redacted_excerpt: str
    freshness: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    parsed: List[Dict[str, Any]] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)

    @property
    def semantic(self) -> List[Dict[str, Any]]:
        """Compatibility-friendly name for the canonical parsed log values."""
        return self.parsed


@dataclass
class EvidenceBundle:
    alert_id: str
    window: Dict[str, Any]
    items: List[EvidenceItem] = field(default_factory=list)
    unavailable_sources: List[str] = field(default_factory=list)

    def serialized_text(self) -> str:
        lines = [f"--- EVIDENCE BUNDLE FOR ALERT {self.alert_id} ---"]
        if self.unavailable_sources:
            lines.append(f"UNAVAILABLE SOURCES: {', '.join(self.unavailable_sources)}")

        for item in self.items:
            profile_metadata = f" | Profile: {item.metadata}" if item.metadata else ""
            lines.append(
                f"[{item.id}] Type: {item.type} | Template: {item.query_template_id}{profile_metadata}\n"
                f"Time Range: {item.time_range.get('start')} -> {item.time_range.get('end')}\n"
                f"Content:\n{item.redacted_excerpt}\n"
            )
        return "\n".join(lines)


class PrometheusEvidenceClient:
    def __init__(
        self,
        base_url: Optional[str] = None,
        registry: Optional[MetricQueryRegistry] = None,
        source_catalog: Optional[Any] = None,
        transport: Optional[httpx.BaseTransport] = None,
    ):
        self.base_url = (base_url or settings.PROMETHEUS_URL).rstrip("/")
        self.registry = registry or load_configured_metric_queries()
        self.source_catalog = source_catalog
        self.transport = transport

    def _resolve_base_url(self, params: Dict[str, str]) -> str:
        source_id = params.get("telemetry_source")
        if not source_id:
            return self.base_url
        if self.source_catalog is None:
            from aiops_its.lab.application_catalog import load_configured_application_catalog

            self.source_catalog = load_configured_application_catalog().telemetry_sources
        return str(self.source_catalog.get(source_id).url).rstrip("/")

    async def query(self, template_id: str, params: Dict[str, str], start: datetime, end: datetime) -> List[EvidenceItem]:
        service = sanitize_identifier(str(params.get("service") or "unknown-service"))
        query_expr, resolved_template_id, fallback = self.registry.render(template_id, params)

        url = f"{self._resolve_base_url(params)}/api/v1/query_range"
        request_params = {
            "query": query_expr,
            "start": str(int(start.timestamp())),
            "end": str(int(end.timestamp())),
            "step": "15s",
        }

        client_kwargs: Dict[str, Any] = {"timeout": 5.0}
        if self.transport is not None:
            client_kwargs["transport"] = self.transport

        async with httpx.AsyncClient(**client_kwargs) as client:
            resp = await client.get(url, params=request_params)
            resp.raise_for_status()
            data = resp.json()

        results = data.get("data", {}).get("result", [])
        results_with_observations = [result for result in results if result.get("values")]
        if not results_with_observations:
            return []

        truncated_series = max(0, len(results_with_observations) - 200)
        capped_results = results_with_observations[:200]
        truncated_points = 0
        parsed_series: List[Dict[str, Any]] = []

        for r in capped_results:
            metric_labels = r.get("metric", {})
            values = r.get("values", [])
            if len(values) > 1000:
                truncated_points += len(values) - 1000
            valid_values = []
            for item in values[:1000]:
                if not (isinstance(item, (list, tuple)) and len(item) == 2):
                    continue
                try:
                    ts = float(item[0])
                    val = float(item[1])
                    if math.isfinite(ts) and math.isfinite(val):
                        valid_values.append({"timestamp": ts, "value": val})
                except (TypeError, ValueError):
                    continue
            parsed_series.append({
                "labels": {str(k): str(v) for k, v in sorted(metric_labels.items())},
                "values": valid_values,
            })

        excerpt_lines = []
        for r in capped_results:
            metric_labels = r.get("metric", {})
            values = r.get("values", [])
            latest_val = values[-1][1] if values else "N/A"
            excerpt_lines.append(f"Metric: {metric_labels} | Latest Value: {latest_val} req/s or sec")

        excerpt = "\n".join(excerpt_lines) if excerpt_lines else "No metric data found in range"
        checksum = hashlib.sha256(excerpt.encode("utf-8")).hexdigest()

        metadata: Dict[str, Any] = {}
        if truncated_series > 0:
            metadata["truncated_series"] = truncated_series
        if truncated_points > 0:
            metadata["truncated_points"] = truncated_points

        return [
            EvidenceItem(
                id=_scoped_evidence_id("metric", template_id, params),
                type="METRIC",
                query_template_id=template_id,
                parameters={
                    "service": service,
                    "application": sanitize_identifier(str(params.get("application", "unknown-application"))),
                    "environment": sanitize_identifier(
                        str(params.get("environment", "unknown-environment"))
                    ),
                    "metric_query_id": resolved_template_id,
                    "fallback": fallback,
                    "query": query_expr,
                    "telemetry_source": params.get("telemetry_source", "vietops-local"),
                },
                time_range={"start": start.isoformat(), "end": end.isoformat()},
                checksum=checksum,
                redacted_excerpt=excerpt,
                freshness=datetime.now(timezone.utc),
                parsed=parsed_series,
                metadata=metadata,
            )
        ]


class LokiEvidenceClient:
    def __init__(
        self,
        base_url: Optional[str] = None,
        registry: Optional[LogProfileRegistry] = None,
    ):
        self.base_url = (base_url or settings.LOKI_URL).rstrip("/")
        self._pinned_registry = registry
        if registry is None:
            live_log_profiles()  # fail fast on an invalid YAML profile file

    @property
    def registry(self) -> LogProfileRegistry:
        """Pinned registry (tests, lab) or the live built-in + custom registry."""
        return self._pinned_registry if self._pinned_registry is not None else live_log_profiles()

    @registry.setter
    def registry(self, value: Optional[LogProfileRegistry]) -> None:
        self._pinned_registry = value

    async def query(
        self,
        template_id: str,
        params: Dict[str, str],
        start: datetime,
        end: datetime,
        log_type: Optional[str] = None,
    ) -> List[EvidenceItem]:
        requested_log_type = log_type or params.get("log_type") or "raw_text"
        label_params = {
            key: value
            for key, value in params.items()
            if key in {"service", "environment", "host", "source", "region"}
        }
        label_params.setdefault("service", "unknown-service")
        label_params.setdefault(
            "environment",
            getattr(settings, "ENVIRONMENT", "unknown-environment") or "unknown-environment",
        )
        registry = self.registry
        profile = registry.resolve(requested_log_type)
        safe_label_params = registry.sanitize_label_parameters(
            requested_log_type,
            label_params,
        )

        # ``errors`` was accepted by the old direct client API.  Keep that
        # spelling as an adapter while all actual queries remain profile-owned.
        render_template_id = template_id
        if render_template_id == "errors" and render_template_id not in profile.query_templates:
            render_template_id = "error_logs"
        query_expr = registry.render_query(
            requested_log_type,
            render_template_id,
            safe_label_params,
        )

        url = f"{self.base_url}/loki/api/v1/query_range"
        request_params = {
            "query": query_expr,
            "start": str(int(start.timestamp() * 1e9)),
            "end": str(int(end.timestamp() * 1e9)),
            "limit": 20,
        }

        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(url, params=request_params)
            resp.raise_for_status()
            data = resp.json()

        streams = data.get("data", {}).get("result", [])
        parsed_logs: List[Dict[str, Any]] = []

        for stream in streams:
            stream_labels = stream.get("stream", {}) or {}
            values = stream.get("values", [])
            for val in values:
                if not isinstance(val, (list, tuple)) or len(val) < 2:
                    continue
                raw_log = val[1]
                raw_log = raw_log if isinstance(raw_log, str) else str(raw_log)
                canonical = profile.parse(
                    raw_log,
                    timestamp=_loki_timestamp(val[0]),
                    labels={**label_params, **stream_labels},
                )
                parsed_logs.append(canonical)

        excerpt, parsed_logs = _build_bounded_semantic_excerpt(parsed_logs)
        if not excerpt:
            return []

        checksum = hashlib.sha256(excerpt.encode("utf-8")).hexdigest()
        resolution_metadata = dict(profile.metadata)
        parameters: Dict[str, Any] = {
            **safe_label_params,
            "requested_log_type": requested_log_type,
            "profile_log_type": profile.log_type,
            "profile_version": "1",
            "fallback": bool(profile.metadata.get("fallback", False)),
            "application": sanitize_identifier(str(params.get("application", "unknown-application"))),
            "environment": safe_label_params.get(
                "environment", params.get("environment", "unknown-environment")
            ),
            "query": query_expr,
        }

        return [
            EvidenceItem(
                id=_scoped_evidence_id(
                    "log",
                    template_id,
                    params,
                    qualifier=profile.log_type,
                ),
                type="LOG",
                query_template_id=template_id,
                parameters=parameters,
                time_range={"start": start.isoformat(), "end": end.isoformat()},
                checksum=checksum,
                redacted_excerpt=excerpt,
                freshness=datetime.now(timezone.utc),
                parsed=parsed_logs,
                metadata=resolution_metadata,
            )
        ]


def _smart_evidence_item(alert: "AlertRecord", window: Dict[str, Any], payload: Dict[str, Any]) -> Optional["EvidenceItem"]:
    """Render ``SmartEvidenceAdapter.collect``'s result as a citable item.

    When evidence is unavailable, this still returns an item that says so
    explicitly (``reason``) -- never omits the item entirely and never
    invents a plausible-looking band/ETA/peer summary in its place.
    """

    monitor_id = payload.get("monitor_id") or alert.labels.get("monitor_id") or "unknown-monitor"
    entity_id = payload.get("entity_id") or alert.labels.get("entity_id") or "unknown-entity"
    evidence_id = sanitize_identifier(f"ev-smart-{monitor_id}-{entity_id}")[:64]

    if not payload.get("available"):
        excerpt = (
            "SMART ALERTING EVIDENCE: UNAVAILABLE "
            f"(monitor={monitor_id} entity={entity_id} reason={payload.get('reason', 'unknown')})"
        )
    else:
        lines = [
            f"SMART ALERTING EVIDENCE (monitor={monitor_id} entity={entity_id})",
            f"evaluated_at={payload.get('evaluated_at')} data_status={payload.get('data_status')} "
            f"anomalous={payload.get('anomalous')} reason={payload.get('reason')}",
        ]
        details = payload.get("details") or {}
        if details:
            lines.append("details=" + ", ".join(f"{k}={v}" for k, v in sorted(details.items())))
        excerpt = "\n".join(lines)

    checksum = hashlib.sha256(excerpt.encode("utf-8")).hexdigest()
    return EvidenceItem(
        id=evidence_id,
        type="SMART_DETECTION",
        query_template_id="smart_evidence_adapter",
        parameters={"monitor_id": monitor_id, "entity_id": entity_id, "available": bool(payload.get("available"))},
        time_range={"start": window.get("start"), "end": window.get("end")},
        checksum=checksum,
        redacted_excerpt=excerpt,
        freshness=datetime.now(timezone.utc),
        parsed=[payload] if payload.get("available") else [],
        metadata={"reason": payload.get("reason")} if not payload.get("available") else {},
    )


class EvidenceCollector:
    def __init__(
        self,
        prom_client: Optional[Any] = None,
        loki_client: Optional[Any] = None,
        benchmark_provider: Optional[Any] = None,
        registry: Optional[LogProfileRegistry] = None,
        service_defaults: Optional[Dict[str, str]] = None,
        service_registry: Optional[ServiceRegistry] = None,
        signal_registry: Optional[SignalFamilyRegistry] = None,
        metric_registry: Optional[MetricQueryRegistry] = None,
        pattern_analyzer: Optional[LogPatternAnalyzer] = None,
        evidence_gateway: Optional[Any] = None,
        trace_sink: Optional[Callable[[TraceEventDraft], None]] = None,
        its_evidence_provider: Optional[Any] = None,
        trace_client: Optional[Any] = None,
        smart_evidence_adapter: Optional[Any] = None,
        smart_evidence_session_factory: Optional[Callable[[], Any]] = None,
    ):
        self.its_evidence_provider = its_evidence_provider
        self.trace_client = trace_client
        # Smart-alerting evidence (Task 9) is read from its own short-lived
        # DB session -- evidence collection runs outside the RCA service's
        # own transaction (see rca/service.py), so this never shares or
        # blocks on another caller's session. A test/lab caller may inject
        # a ready-made adapter directly; production lazily builds one per
        # collection via ``smart_evidence_session_factory``.
        self.smart_evidence_adapter = smart_evidence_adapter
        self.smart_evidence_session_factory = smart_evidence_session_factory
        self.prom_client = prom_client or PrometheusEvidenceClient()
        self._pinned_registry = registry
        if registry is None:
            live_log_profiles()  # fail fast on an invalid YAML profile file
        self.service_defaults = dict(service_defaults or {})
        self.service_registry = service_registry or load_configured_service_registry()
        self.signal_registry = signal_registry or load_configured_signal_families()
        self.metric_registry = metric_registry or load_configured_metric_queries()
        self.pattern_analyzer = pattern_analyzer or LogPatternAnalyzer()
        self.loki_client = loki_client or LokiEvidenceClient(registry=registry)
        # Benchmark evidence belongs to an explicit Lab composition.  The
        # production collector must never import the Lab provider implicitly.
        self.benchmark_provider = benchmark_provider
        self.evidence_gateway = evidence_gateway
        self.trace_sink = trace_sink
        if isinstance(self.prom_client, PrometheusEvidenceClient):
            self.prom_client.registry = self.metric_registry
        if registry is not None and isinstance(self.loki_client, LokiEvidenceClient):
            self.loki_client.registry = registry

    @property
    def registry(self) -> LogProfileRegistry:
        return self._pinned_registry if self._pinned_registry is not None else live_log_profiles()

    @registry.setter
    def registry(self, value: Optional[LogProfileRegistry]) -> None:
        self._pinned_registry = value

    async def _collect_smart_evidence(self, alert: AlertRecord, window: Dict[str, Any]) -> Dict[str, Any]:
        if self.smart_evidence_adapter is not None:
            return await self.smart_evidence_adapter.collect(alert, window)

        from aiops_its.detection.smart.evidence import SmartEvidenceAdapter

        session_factory = self.smart_evidence_session_factory
        if session_factory is None:
            from aiops_its.platform_kernel.database import get_session_factory

            session_factory = get_session_factory()
            self.smart_evidence_session_factory = session_factory

        async with session_factory() as session:
            adapter = SmartEvidenceAdapter(session)
            return await adapter.collect(alert, window)

    def _resolve_service_context(self, alert: AlertRecord):
        return self.service_registry.resolve(
            alert.service,
            environment=alert.environment,
            labels=alert.labels,
        )

    def _select_log_bindings(self, alert: AlertRecord) -> list[LogBinding]:
        """Resolve one or more workload log profiles without alert-name branches."""
        explicit = alert.labels.get("log_type")
        if explicit:
            return [LogBinding(profile=explicit)]

        if alert.service in self.service_defaults:
            return [LogBinding(profile=self.service_defaults[alert.service])]

        context = self._resolve_service_context(alert)
        bindings = list(context.selected_log_bindings(alert.labels))
        if bindings:
            return bindings

        configured_default = self.registry.default_for_service(alert.service)
        if configured_default:
            return [LogBinding(profile=configured_default)]

        return [LogBinding(profile=profile) for profile in self.service_registry.default_log_profiles]

    def _select_log_type(self, alert: AlertRecord) -> str:
        # Compatibility helper for callers that still expect one profile.
        return self._select_log_bindings(alert)[0].profile

    def _annotate_log_items(
        self,
        items: List[EvidenceItem],
        requested_log_type: str,
        profile_version: str = "1",
        scope_params: Optional[Dict[str, Any]] = None,
    ) -> None:
        resolution = self.registry.resolve(requested_log_type)
        for item in items:
            if getattr(item, "type", None) != "LOG":
                continue
            item.id = _scoped_evidence_id(
                "log",
                item.query_template_id,
                scope_params or getattr(item, "parameters", {}),
                qualifier=f"{resolution.log_type}@{profile_version}",
            )
            item.parameters = {
                **getattr(item, "parameters", {}),
                "log_type": resolution.log_type,
                "requested_log_type": requested_log_type,
                "profile_log_type": resolution.log_type,
                "profile_version": profile_version,
                "fallback": bool(resolution.metadata.get("fallback", False)),
            }
            item.metadata = {
                **getattr(item, "metadata", {}),
                **resolution.metadata,
            }

    async def collect(
        self,
        alert: AlertRecord,
        trace_sink: Optional[Callable[[TraceEventDraft], None]] = None,
    ) -> EvidenceBundle:
        sink = trace_sink or self.trace_sink

        def emit(
            *,
            kind: TraceEventKind,
            status: TraceEventStatus,
            tool: str,
            args: Optional[Dict[str, Any]] = None,
            summary: Optional[str] = None,
            evidence_ids: Optional[List[str]] = None,
        ) -> None:
            if sink is None:
                return
            sink(
                TraceEventDraft(
                    phase="collection",
                    kind=kind,
                    status=status,
                    tool=tool,
                    args=args or {},
                    observation_summary=summary,
                    evidence_ids=evidence_ids or [],
                )
            )

        def observe(tool: str, items: List[EvidenceItem]) -> None:
            emit(
                kind=TraceEventKind.OBSERVATION,
                status=(TraceEventStatus.COMPLETED if items else TraceEventStatus.UNAVAILABLE),
                tool=tool,
                summary=(
                    f"Collected {len(items)} bounded evidence item(s)."
                    if items
                    else "The source returned no usable evidence for the incident window."
                ),
                evidence_ids=[item.id for item in items],
            )

        now = datetime.now(timezone.utc)
        raw_start = alert.starts_at or now
        if raw_start.tzinfo is None:
            raw_start = raw_start.replace(tzinfo=timezone.utc)
        start_time = raw_start - timedelta(minutes=10)

        raw_end = alert.ends_at or now
        if raw_end.tzinfo is None:
            raw_end = raw_end.replace(tzinfo=timezone.utc)
        end_time = raw_end + timedelta(minutes=2)

        window = {
            "start": start_time.isoformat(),
            "end": end_time.isoformat(),
        }

        bundle = EvidenceBundle(alert_id=alert.id, window=window)
        if self.benchmark_provider is not None:
            tool = "benchmark_evidence.collect"
            emit(
                kind=TraceEventKind.TOOL_ACTION,
                status=TraceEventStatus.RUNNING,
                tool=tool,
                args={"alert_id": alert.id, "service": alert.service, "window": window},
            )
            try:
                items = await self.benchmark_provider.collect(alert, start_time, end_time)
                bundle.items.extend(items)
                observe(tool, items)
            except Exception as ex:
                logger.warning(f"Benchmark fixture collection failed: {ex}")
                bundle.unavailable_sources.append("BENCHMARK_FIXTURE")
                emit(
                    kind=TraceEventKind.OBSERVATION,
                    status=TraceEventStatus.FAILED,
                    tool=tool,
                    summary="Benchmark evidence collection failed.",
                )

        # Once enabled, all live evidence is routed through the typed gateway.
        # Lab compositions can still pass an explicit benchmark provider above;
        # no production path imports or constructs one implicitly.
        if self.evidence_gateway is not None and getattr(settings, "PROVIDER_GATEWAY_ENABLED", False):
            tool = "evidence_gateway.collect"
            emit(
                kind=TraceEventKind.TOOL_ACTION,
                status=TraceEventStatus.RUNNING,
                tool=tool,
                args={"alert_id": alert.id, "service": alert.service, "window": window},
            )
            try:
                from aiops_its.agent.incident.input_policy import InvestigationInputPolicy

                gateway_bundle = await self.evidence_gateway.collect(
                    InvestigationInputPolicy().compile(alert),
                    {"window": window, "alert_id": alert.id},
                )
                if gateway_bundle is not None:
                    observe(tool, list(gateway_bundle.items))
                    return gateway_bundle
                observe(tool, [])
            except Exception as ex:
                logger.warning(f"Provider evidence gateway failed: {ex}")
                for source in ("PROMETHEUS", "LOKI"):
                    if source not in bundle.unavailable_sources:
                        bundle.unavailable_sources.append(source)
                emit(
                    kind=TraceEventKind.OBSERVATION,
                    status=TraceEventStatus.FAILED,
                    tool=tool,
                    summary="Provider evidence gateway collection failed.",
                )
                return bundle
        params = {"service": alert.service, "environment": alert.environment}
        params["telemetry_source"] = alert.labels.get("telemetry_source", "vietops-local")
        signal_family = alert.labels.get("signal_family")
        signal_plan = self.signal_registry.plan_for(signal_family, alert.alert_name)
        params["signal_family"] = signal_plan.family
        context = self._resolve_service_context(alert)
        params["application"] = context.application_id

        # Signal families are configuration, and may resolve to any number of
        # metric templates. Alert names are compatibility aliases only.
        prom_templates = list(
            context.metric_templates_for(signal_plan.family, signal_plan.metric_templates)
        )
        if not prom_templates:
            prom_templates = ["http_requests_5xx_rate"]

        # A service may expose several workloads and several log formats. Only
        # query templates explicitly bound to the selected signal are planned.
        log_bindings = self._select_log_bindings(alert)
        planned_log_queries: list[tuple[str, str, str]] = []
        requested_log_templates = list(signal_plan.log_templates) or ["error_logs"]
        for binding in log_bindings:
            available_templates = list(binding.templates)
            selected_templates = [
                template
                for template in requested_log_templates
                if not available_templates or template in available_templates
            ]
            # A profile with no explicit template list delegates to the signal
            # family. If its list has no overlap, skip it rather than querying
            # an unrelated log intent.
            for template in selected_templates:
                planned_log_queries.append((binding.profile, binding.profile_version, template))

        # Keep a deterministic fallback for an incomplete service catalog.
        if not planned_log_queries:
            planned_log_queries = [
                (binding.profile, binding.profile_version, requested_log_templates[0])
                for binding in log_bindings
            ]

        # Avoid duplicate profile/template queries when multiple workload
        # matchers resolve to the same binding.
        planned_log_queries = list(dict.fromkeys(planned_log_queries))

        # Collect Prometheus
        for t_id in prom_templates:
            tool = "query_prometheus_metric"
            emit(
                kind=TraceEventKind.TOOL_ACTION,
                status=TraceEventStatus.RUNNING,
                tool=tool,
                args={"template_id": t_id, **params, "window": window},
            )
            try:
                items = await self.prom_client.query(t_id, params, start_time, end_time)
                bundle.items.extend(items)
                observe(tool, items)
            except Exception as ex:
                logger.warning(f"Prometheus query failed for {t_id}: {ex}")
                if "PROMETHEUS" not in bundle.unavailable_sources:
                    bundle.unavailable_sources.append("PROMETHEUS")
                emit(
                    kind=TraceEventKind.OBSERVATION,
                    status=TraceEventStatus.FAILED,
                    tool=tool,
                    summary=f"Prometheus query '{t_id}' failed.",
                )

        # Collect Loki
        for requested_log_type, profile_version, t_id in planned_log_queries:
            tool = "query_loki_logs"
            emit(
                kind=TraceEventKind.TOOL_ACTION,
                status=TraceEventStatus.RUNNING,
                tool=tool,
                args={
                    "template_id": t_id,
                    "log_type": requested_log_type,
                    **params,
                    "window": window,
                },
            )
            try:
                try:
                    items = await self.loki_client.query(
                        t_id,
                        params,
                        start_time,
                        end_time,
                        log_type=requested_log_type,
                    )
                except TypeError as ex:
                    # Existing test doubles and integrations use the original
                    # four-argument query contract.
                    if "log_type" not in str(ex):
                        raise
                    items = await self.loki_client.query(t_id, params, start_time, end_time)
                self._annotate_log_items(items, requested_log_type, profile_version, params)
                bundle.items.extend(items)
                observe(tool, items)
            except Exception as ex:
                logger.warning(f"Loki query failed for {t_id}: {ex}")
                if "LOKI" not in bundle.unavailable_sources:
                    bundle.unavailable_sources.append("LOKI")
                emit(
                    kind=TraceEventKind.OBSERVATION,
                    status=TraceEventStatus.FAILED,
                    tool=tool,
                    summary=f"Loki query '{t_id}' failed.",
                )

        # IT services: error/slow spans in the window locate the failing hop.
        # ITS field devices emit no spans, so their alerts skip this source.
        if getattr(settings, "TRACE_EVIDENCE_ENABLED", False) and str(
            alert.labels.get("domain", "")
        ).lower() != "its":
            tool = "tempo.search"
            emit(
                kind=TraceEventKind.TOOL_ACTION,
                status=TraceEventStatus.RUNNING,
                tool=tool,
                args={"service": alert.service, "window": window},
            )
            try:
                if self.trace_client is None:
                    from aiops_its.rca.traces import TempoEvidenceClient

                    self.trace_client = TempoEvidenceClient()
                if hasattr(self.trace_client, "collect_for_alert"):
                    items = await self.trace_client.collect_for_alert(alert, start_time, end_time)
                else:
                    items = await self.trace_client.collect(alert.service, start_time, end_time)
                bundle.items.extend(items)
                observe(tool, items)
            except Exception as ex:
                logger.warning(f"Tempo trace evidence failed: {ex}")
                if "TEMPO" not in bundle.unavailable_sources:
                    bundle.unavailable_sources.append("TEMPO")
                emit(
                    kind=TraceEventKind.OBSERVATION,
                    status=TraceEventStatus.FAILED,
                    tool=tool,
                    summary="Tempo trace query failed.",
                )

        # ITS field alerts carry a deterministic topology/live-state item that
        # the model can cite for Patient-0 and blast-radius reasoning.
        if getattr(settings, "ITS_MODULE_ENABLED", False) and str(
            alert.labels.get("domain", "")
        ).lower() == "its":
            tool = "its_topology_context"
            emit(
                kind=TraceEventKind.TOOL_ACTION,
                status=TraceEventStatus.RUNNING,
                tool=tool,
                args={"service": alert.service, "site": alert.labels.get("site"), "window": window},
            )
            try:
                if self.its_evidence_provider is None:
                    from aiops_its.its.evidence import ItsTopologyEvidenceProvider

                    self.its_evidence_provider = ItsTopologyEvidenceProvider()
                items = await self.its_evidence_provider.collect(alert.labels, window)
                bundle.items.extend(items)
                observe(tool, items)
            except Exception as ex:
                logger.warning(f"ITS topology evidence failed: {ex}")
                if "ITS_TOPOLOGY" not in bundle.unavailable_sources:
                    bundle.unavailable_sources.append("ITS_TOPOLOGY")
                emit(
                    kind=TraceEventKind.OBSERVATION,
                    status=TraceEventStatus.FAILED,
                    tool=tool,
                    summary="ITS topology context collection failed.",
                )

        # Smart-alerting evidence: only for an alert actually raised by the
        # smart-detection Prometheus rules (``detector: smart`` label, Task
        # 9). Gated on domain=its the same way the topology provider is --
        # a smart monitor's alerts always carry domain=its today, and this
        # must never run for a generic (non-ITS) alert.
        if getattr(settings, "ITS_MODULE_ENABLED", False) and str(
            alert.labels.get("detector", "")
        ).lower() == "smart":
            tool = "smart_evidence_adapter.collect"
            emit(
                kind=TraceEventKind.TOOL_ACTION,
                status=TraceEventStatus.RUNNING,
                tool=tool,
                args={"service": alert.service, "window": window},
            )
            try:
                payload = await self._collect_smart_evidence(alert, window)
                item = _smart_evidence_item(alert, window, payload)
                items = [item] if item is not None else []
                bundle.items.extend(items)
                observe(tool, items)
            except Exception as ex:
                logger.warning(f"Smart evidence adapter failed: {ex}")
                if "SMART_EVIDENCE" not in bundle.unavailable_sources:
                    bundle.unavailable_sources.append("SMART_EVIDENCE")
                emit(
                    kind=TraceEventKind.OBSERVATION,
                    status=TraceEventStatus.FAILED,
                    tool=tool,
                    summary="Smart alerting evidence collection failed.",
                )

        # If live Loki logs were collected, prefer real log streams over static benchmark fixtures
        live_log_items = [
            it for it in bundle.items
            if str(getattr(it, "type", "")).upper() == "LOG"
            and not str(getattr(it, "id", "")).startswith("ev-benchmark-log")
        ]
        if live_log_items:
            bundle.items = [
                it for it in bundle.items
                if not str(getattr(it, "id", "")).startswith("ev-benchmark-log")
            ]

        window_minutes = max((end_time - start_time).total_seconds() / 60.0, 1.0)
        for item in bundle.items:
            if str(getattr(item, "type", "")).upper() == "LOG":
                self.pattern_analyzer.analyze_evidence_item(
                    item,
                    service=alert.service,
                    window_minutes=window_minutes,
                )

        return bundle
